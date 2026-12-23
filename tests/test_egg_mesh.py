"""拾蛋静态路径。只替换归档核对和方格生成，使用原路网搜索、剖面与避让。"""
from collections import Counter
from dataclasses import replace
from math import dist, inf, nan, nextafter
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from src.kibo import egg_patrol, foot_approach, susu
from src.kibo.air_line import crosses_caution
from src.kibo.patrol import Hold, PROJECTIONS, VERSION
from src.kibo.patrol_mesh import apc_eggs as eggs, apc_network as net
from src.kibo.patrol_mesh.apc_flight import Terrain
from src.kibo.patrol_mesh.apc_verify import check_path


class EggMesh(TestCase):
    def setUp(self):
        self.enterContext(patch.object(susu, "load", side_effect=lambda: self.catalog))
        self.raw = self.enterContext(patch.object(foot_approach, "_verified_links", return_value=((), ())))
        self.nodes = self.enterContext(patch.object(net, "nodes"))
        self.scene("xysg")

    def scene(self, region):
        cx, cz, side = PROJECTIONS[region]
        self.mesh = NS(region=region, version=VERSION, map_params=(cx, cz, side),
                       world=lambda x, y: (cx+(x-4096.)*side/8192, cz-(y-4096.)*side/8192),
                       hits=lambda x, z: ((10., 0),), levels=lambda x, z: (10.,),
                       vertices=(), triangles=(), first=(), tags=(), origin=(), rot=(), grid=())
        self.t = Terrain(self.mesh, lambda a, b: [(10., 90.)], lambda a, b: True)
        self.t.verified_folder = Path(VERSION)
        self.volumes = tuple(NS(scale=s, base=0., side=64//s, ny=100, bounds=(), chunks={})
                             for s in ((1,) if region == "xysg" else (1, 2)))
        self.cells = {(x, 0): (26., 40.) for x in range(6)}
        self.nodes.return_value = self.cells
        self.gate = self.point("station", 4., "transfer", "合成平原·简易节点", "subTransfer")
        self.near = self.point("a", 21.5)
        self.named = self.point("b", 37.5, name="柔风鹰的蛋")
        self.gated = replace(self.point("prereq", 71.), prereq="未解锁")
        self.far = self.point("far", 310.)
        self.events = [self.point(k, x, k) for x, k in
                       ((-160., "exploreChallenge"), (-180., "kiboDuel"), (-200., "boss"))]
        self.catalog = NS(points=[self.near, self.named, self.gated, self.far, self.gate, *self.events])

    def point(self, sid, x, category="eggNest", name="神秘的蛋", sub=None):
        xy = net.pixel(self.mesh, (x, 4.))
        return susu.SusuPoint(sid, name, category, sub, None, self.t.region, *xy, None)

    def preview(self, **kw):
        return eggs.plan(self.t, self.volumes, self.catalog, **kw)

    def test_full_partition_both_regions_and_no_pickup(self):
        for region in PROJECTIONS:
            with self.subTest(region=region):
                self.scene(region)
                other = "xysg" if region == "fls" else "fls"
                self.catalog.points.append(replace(self.near, region=other))
                report = self.preview()
                self.assertEqual(report.region, region)
                self.assertEqual(report.nests, eggs.directory(egg_patrol.catalog(self.catalog), region))
                self.assertEqual([n.sid for n in report.nests], ["a", "b", "prereq", "far"])
                self.assertEqual(sum(n.renewable for n in report.nests), 3)
                self.assertEqual(set(report.blocked), {"prereq", "far"})
                self.assertEqual(report.unseen, ("far",))
                self.assertIn("前置", report.blocked["prereq"])
                self.assertEqual((report.executable, report.grounded, report.picked), (False, False, 0))
                self.assertIn("未拾取", report.summary())
                trip, = report.trips
                scout, = report.scouts
                self.assertEqual([sid for _, sid in scout.stops], ["prereq"])
                self.assertEqual([s.nest.sid for _, s in trip.stops], ["a", "b"])
                for row in (trip, scout):
                    self.assertEqual(row.station, self.gate.sid)
                    self.assertEqual(row.path[0], (0, 0))
                    check_path(self.cells, {"route": row.path, "spans": row.spans})
                    for index, _ in row.stops:
                        self.assertEqual(index, row.path.index(row.path[index]))
                for index, stop in trip.stops:
                    self.assertEqual(stop.node, trip.path[index])
                    self.assertEqual(stop.nest.version, VERSION)
                    self.assertEqual(stop.ground, 10.)
                    self.assertLessEqual(dist(stop.landing, stop.nest.xy)*stop.scale, .701)
                    self.assertTrue(26. <= stop.height <= 40.)
                self.raw.assert_called()

    def test_markers_change_priority_only_and_visits_are_not_duplicated(self):
        # 入口在中间。优先远端后再折回时会重访起点和前段格，不能重复分配。
        gate = self.point("station", 12., "transfer", "合成平原·简易节点", "subTransfer")
        origin = self.point("origin", 12.5)
        target = self.point("priority", 2.)
        self.catalog.points = [target, origin, self.named, gate, *self.events]
        self.assertEqual(self.preview().trips[0].stops[1][1].nest.sid, "priority")
        markers = (("xysg", (self.named.x, self.named.y)), ("fls", (target.x, target.y)))
        report = self.preview(markers=markers)
        self.assertEqual(report.unmatched, 1)
        trip, = report.trips
        self.assertEqual(trip.path.count((1, 0)), 2)
        self.assertEqual([(i, s.nest.sid) for i, s in trip.stops], [(0, "origin"), (3, "b"), (7, "priority")])
        self.assertEqual(Counter(n.sid for n in report.nests), Counter(("priority", "origin", "b")))

    def test_multiple_near_stops_on_same_node_preserve_each_sid(self):
        second = self.point("second", 18.)
        self.catalog.points = [self.near, second, self.gate, *self.events]
        unique = net.pixel(self.mesh, (11., 4.))
        trip, = self.preview(markers=(("xysg", unique),)).trips
        self.assertEqual([(i, s.nest.sid) for i, s in trip.stops], [(2, "second"), (2, "a")])

    def test_same_coordinates_stay_distinct_but_never_become_unique_interactions(self):
        copy = replace(self.near, sid="other")
        self.catalog.points = [self.near, copy, self.gate, *self.events]
        report = self.preview(markers=(("xysg", (copy.x, copy.y)),))
        self.assertEqual(report.unmatched, 1)
        self.assertFalse(report.trips)
        self.assertEqual(set(report.blocked), {"a", "other"})
        self.assertEqual([sid for row in report.scouts for _, sid in row.stops], ["a", "other"])

    def test_duplicate_sid_invalid_location_or_wrong_name_binding(self):
        for p in (self.near, replace(self.near, sid="new", x=nan), replace(self.near, sid="new", sub="错误")):
            with patch.object(self.catalog, "points", [*self.catalog.points, p]), self.assertRaises(Hold):
                self.preview()
        self.nodes.assert_not_called()

    def test_missing_caution_or_egg_only_catalog_is_not_usable(self):
        for category in ("exploreChallenge", "kiboDuel", "boss", "eggNest"):
            points = [p for p in self.catalog.points if p.category != category]
            with self.subTest(category=category), patch.object(self.catalog, "points", points), self.assertRaises(Hold):
                self.preview()
        with self.assertRaises(Hold):
            eggs.plan(self.t, self.volumes, egg_patrol.catalog(self.catalog))
        self.nodes.assert_not_called()

    def test_partial_catalog_missing_one_hazard_or_competing_station_is_rejected(self):
        for extra in (self.point("event", 7., "exploreChallenge"),
                      replace(self.gate, region="fls", sid="homonym"),
                      replace(self.named, sid="omitted")):
            complete = NS(points=[*self.catalog.points, extra])
            with patch.object(susu, "load", return_value=complete), self.assertRaisesRegex(Hold, "目录"):
                self.preview()

    def test_wrong_mesh_or_mixed_volume_sets_rejected_before_search(self):
        for obj, attr, bad in ((self.mesh, "version", "old"), (self.mesh, "region", "fls"),
                               (self.mesh, "map_params", PROJECTIONS["fls"]),
                               (self.t, "scale", nextafter(self.t.scale, inf)), (self.volumes[0], "scale", True)):
            with self.subTest(attr=attr), patch.object(obj, attr, bad), self.assertRaises(Hold):
                self.preview()
        self.scene("fls")
        with self.assertRaises(Hold):
            eggs.plan(self.t, self.volumes[:1], self.catalog)
        self.raw.side_effect = Hold("体素与原始网格不符")
        with self.assertRaisesRegex(Hold, "体素"):
            self.preview()
        self.nodes.assert_not_called()

    def test_ambiguous_cross_scene_or_gated_station_cannot_seed_a_route(self):
        for gates in ([replace(self.gate, sub="sceneBorderTransfer")], [replace(self.gate, prereq="需要解锁")],
                      [self.gate, replace(self.gate, sid="other", region="fls")],
                      [self.gate, replace(self.gate, sid="border", name="出口", sub="sceneBorderTransfer")], []):
            with patch.object(self.catalog, "points", [self.near, *gates, *self.events]):
                result = self.preview()
                self.assertFalse(result.trips or result.scouts)
                self.assertEqual(result.unseen, ("a",))

    def test_water_multilayer_and_missing_surfaces_never_become_near(self):
        self.catalog.points = [self.near, self.gate, *self.events]
        for hits in ((), ((10., 1),), ((10., 0), (11., 0)), ((10., 0), (180., 0))):
            with self.subTest(hits=hits):
                self.mesh.hits = lambda x, z: hits if x > 18. else ((10., 0),)
                self.mesh.levels = lambda x, z: tuple(h for h, _ in hits)
                report = self.preview()
                self.assertFalse(report.trips)
                self.assertEqual(bool(report.scouts), bool(hits and hits[-1][0] < 100.))

    def test_nine_point_pad_and_true_return_height_are_required(self):
        self.catalog.points = [self.near, self.gate, *self.events]
        self.mesh.hits = lambda x, z: ((10.6 if x > 18. and abs(z-4.) > .75 else 10., 0),)
        self.assertFalse(self.preview().trips)
        self.mesh.hits = lambda x, z: ((10., 0),)
        self.t.bands = lambda a, b: [(10., 41. if a == b and .75 < dist(a, (21.5, 4.)) < 2.3 else 90.)]
        # 中心和 20 米初筛通过，实际接入高度 33 米要求外围顶面严格大于 41 米。
        self.assertFalse(self.preview().trips)
        self.t.bands = lambda a, b: [(10., nextafter(41., inf)
                                     if a == b and .75 < dist(a, (21.5, 4.)) < 2.3 else 90.)]
        self.assertTrue(self.preview().trips)

    def test_both_directions_of_ground_link_required(self):
        self.catalog.points = [self.near, self.gate, *self.events]
        for inbound in (True, False):
            def allowed(start, end):
                landing = end if inbound else start
                return start == end or dist(landing, (self.near.x, self.near.y))*self.t.scale > 1.

            with self.subTest(inbound=inbound), patch.object(self.t, "allowed", allowed):
                report = self.preview()
                self.assertFalse(report.trips)
                self.assertIn("往返", report.blocked["a"])

    def test_reverse_profile_must_admit_the_same_height(self):
        self.catalog.points = [self.near, self.gate, *self.events]
        # 仅从空中格飞向落点时受限。反向算出的高度不能直接用于两个方向。
        def bands(a, b):
            return [(10., 38.)] if a != b and dist(b, (21.5, 4.)) <= .71 else [(10., 90.)]

        self.t.bands = bands
        report = self.preview()
        self.assertFalse(report.trips)
        self.assertEqual(report.blocked["a"], "近地往返没有共同通行高度")

    def test_caution_is_a_hard_barrier_for_graph_entry_and_both_side_legs(self):
        self.catalog.points = [self.named, self.gate, *self.events]
        barrier = {(2, 0)}
        with patch.object(net, "caution_cells", return_value=barrier):
            report = self.preview()
            self.assertFalse(report.trips)
            self.assertTrue(report.scouts)
            for trip in report.scouts:
                self.assertTrue(set(trip.path).isdisjoint(barrier))
                positions = [(self.gate.x, self.gate.y), *(net.pixel(self.mesh, net.world(p)) for p in trip.path)]
                self.assertFalse(any(crosses_caution(self.t, barrier, a, b) for a, b in zip(positions, positions[1:])))
        self.assertIn((2, 0), self.cells)
        with patch.object(net, "caution_cells", return_value={(0, 0)}):
            self.assertEqual(self.preview().unseen, ("b",))

    def test_real_challenge_and_duel_reject_near_and_restrict_entry(self):
        for category in ("exploreChallenge", "kiboDuel"):
            nearby = self.point("event", 38., category)
            with patch.object(self.catalog, "points", [*self.catalog.points, nearby]):
                report = self.preview()
                self.assertFalse(report.trips or report.scouts)
                self.assertEqual(len(report.unseen), 4)

    def test_side_leg_cannot_cut_blocked_corner_even_if_both_endpoints_are_free(self):
        xy = net.pixel(self.mesh, net.world((1, 1)))
        with patch.object(net, "entry_windows", wraps=net.entry_windows) as entry:
            self.assertIsNone(eggs._link(self.t, xy, (0, 0), (26., 40.), {(1, 0)}))
            entry.assert_not_called()

    def test_empty_graph_and_singleton_trip(self):
        self.cells.clear()
        report = self.preview()
        self.assertEqual(len(report.unseen), len(report.nests))
        self.cells[(0, 0)] = (26., 40.)
        report = self.preview()
        self.assertTrue(report.trips)
        for trip in report.trips+report.scouts:
            self.assertEqual(trip.path, ((0, 0),))
            self.assertEqual(trip.spans, ((0, 0, trip.departure),))

    def test_missing_or_invalid_planned_heights_fail_closed(self):
        for spans in ([], [(0, 4, nan)], [(0, 4, 1000.)], [(0, 1, 28.)]):
            with patch.object(net, "smooth", return_value=spans), self.assertRaises(ValueError):
                self.preview()
        self.cells[(2, 0)] = (nan, 40.)
        with self.assertRaises(Hold):
            self.preview()

    def test_cancel_before_open_and_one_shot_cancel_within_approach(self):
        for value in (None, 0, True):
            with self.assertRaises(Hold):
                self.preview(stopped=lambda: value)
        self.raw.assert_not_called()
        pad = eggs._pad
        flag = []

        def stop_inside(*args):
            result = pad(*args)
            flag.append(True)
            return result

        with patch.object(eggs, "_pad", side_effect=stop_inside), self.assertRaisesRegex(Hold, "停止"):
            self.preview(stopped=lambda: flag.pop() if flag else False)
        self.assertFalse(flag)

    def test_catalog_or_mesh_change_and_late_cancel_discard_whole_plan(self):
        survey = eggs._survey
        for change in ("catalog", "volume", "cancel"):
            self.scene("xysg")
            flag = []

            def interrupt(*args):
                answer = survey(*args)
                if change == "catalog":
                    self.catalog.points.pop()
                elif change == "volume":
                    self.volumes[0].chunks[(0, 0)] = ()
                else:
                    flag.append(True)
                return answer

            with self.subTest(change=change), patch.object(eggs, "_survey", side_effect=interrupt), self.assertRaises(Hold):
                self.preview(stopped=lambda: bool(flag))
