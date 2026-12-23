"""只用合成地形检查传送站诊断。"""
from copy import deepcopy
from math import dist
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo.patrol_mesh.apc_flight import Hold, Terrain
from tools import check_mesh_approach as mod


def station(sid="s", name="测试·简易节点", sub="subTransfer", region="xysg"):
    return NS(name=name, sid=sid, category="transfer", sub=sub, x=100., y=100., region=region)


class ApproachChecks(TestCase):
    def setUp(self):
        self.gate = station()
        self.catalog = NS(points=[self.gate])
        self.mesh = NS(region="xysg", map_params=(4096., -3896., 8192.), world=lambda x, y: (x, 200.-y),
                       hits=lambda x, z: [(18., 0)])
        self.t = Terrain(self.mesh, lambda start, end: [(18., 120.)], lambda a, b: True)
        self.blocked = {(1, 3)}
        self.volumes = (object(),)
        self.survey = object.__new__(mod.Survey)
        self.survey.t = self.t
        self.survey.volumes = self.volumes
        self.survey.catalog = self.catalog
        self.survey.blocked = self.blocked
        self.survey.cancel = mod.stopped
        self.survey.cells = {(13, 12): (35., 60.)}
        self.leg = dict(area=2, entry=dict(station="s", y=36.), route=[(13, 12)], visits=[dict(ids=["a"])])
        guard = patch.object(mod, "guarded", return_value=[(18., 120.)])
        self.guard = guard.start()
        self.addCleanup(guard.stop)

    def test_same_region_exact_id_and_normalized_name(self):
        for extra in (station(name="其他"), station("b", "测试 简易节点", "sceneBorderTransfer"),
                      station("c", "测试・简易节点")):
            with self.subTest(extra=extra), self.assertRaises(Hold):
                mod.unique_station(NS(points=[self.gate, extra]), "xysg", "s")
        catalog = NS(points=[self.gate, station(region="fls")])
        self.assertIs(mod.unique_station(catalog, "xysg", "s"), self.gate)
        with self.assertRaises(Hold):
            mod.unique_station(NS(points=[station(sub="sceneBorderTransfer")]), "xysg", "s")

    def test_offsets_use_metres_and_eight_distinct_bearings(self):
        center = 400., 600.
        self.assertIn(8.52, mod.RADII)
        self.assertIn(11.94, mod.RADII)
        for radius in mod.RADII:
            ring = mod.ring(center, .26, radius)
            self.assertEqual(len(set(ring)), 8 if radius else 1)
            for point in ring:
                self.assertAlmostEqual(dist(point, center)*.26, radius)
        for radius in (-1., float("nan"), True, 15.1):
            with self.assertRaises(Hold):
                mod.ring(center, .26, radius)

    def test_walk_catches_thin_water_step_and_unmapped_side(self):
        args = self.t, self.volumes, self.blocked, (100., 100.), (102., 100.)
        mod.walk_strip(*args)
        for bad in ([], [(18., 1)], [(18., 0), (20., 0)], [(20., 0)]):
            self.mesh.hits = lambda x, z: bad if x == 100.25 and z == 100.5 else [(18., 0)]
            with self.subTest(bad=bad), self.assertRaises(Hold):
                mod.walk_strip(*args)

    def test_walk_rejects_blocked_middle_and_unknown_voxel(self):
        with self.assertRaises(Hold):
            mod.walk_strip(self.t, self.volumes, {(13, 12)}, (101., 100.), (115., 100.))
        for data in (None, [], [(19., 30.)], [(18., 20.4)]):
            self.guard.return_value = data
            with self.assertRaises(Hold):
                mod.walk_strip(self.t, self.volumes, self.blocked, (100., 100.), (100., 100.))

    def test_five_metre_column_and_whole_first_leg(self):
        args = self.t, self.volumes, self.blocked, (100., 100.), (140., 100.), 36.
        self.assertTrue(mod.area_clear(*args))
        self.assertEqual([c.args[-1] for c in self.guard.call_args_list], [5., 5.])
        self.guard.side_effect = [[(18., 100.)], [(29., 100.)]]
        self.assertFalse(mod.area_clear(*args))
        self.guard.side_effect = [[(25., 100.)]]
        self.assertFalse(mod.area_clear(*args))
        self.guard.reset_mock()
        self.assertFalse(mod.area_clear(self.t, self.volumes, {(15, 12)}, *args[3:]))
        self.guard.assert_not_called()

    def test_skips_simulation_on_unsafe_or_moved_entry(self):
        with patch.object(mod.patrol, "_pilot_model") as trial:
            with patch.object(mod.apc_network, "entry_windows", return_value=[(35., 55.)]):
                with self.assertRaisesRegex(Hold, "重算"):
                    self.survey.sample((100., 100.), self.leg, (35., 60.))
            self.survey.blocked = {(12, 12)}
            with self.assertRaisesRegex(Hold, "避让"):
                self.survey.sample((100., 100.), self.leg, (35., 60.))
            trial.assert_not_called()

    def test_nine_cases_required_and_stop_preserved(self):
        with patch.object(mod.apc_network, "entry_windows", return_value=[(36., 55.)]), \
                patch.object(mod.patrol, "_pilot_model", return_value={"cases": 8}) as trial:
            with self.assertRaisesRegex(Hold, "不完整"):
                self.survey.sample((100., 100.), self.leg, (35., 60.))
            self.assertEqual(len(trial.call_args.args[3]), 9)
        self.survey.cancel = lambda: True
        with self.assertRaisesRegex(Hold, "取消"):
            self.survey.station(self.gate)
        with self.assertRaisesRegex(Hold, "取消"):
            self.survey.offsets(self.gate, self.leg)

    def test_diagnostic_cannot_convert_failures_to_success(self):
        self.survey.sample = Mock(side_effect=[None, Hold("层不唯一")] + [None]*7)
        out = self.survey.offsets(self.gate, self.leg, radii=(0., 1.5))
        self.assertEqual([x["passed"] for x in out["offsets"]], [1, 7])
        self.assertEqual(out["offsets"][1]["rejected"], {"层不唯一": 1})
        self.assertNotIn("xy", out)
        with self.assertRaises(Hold):
            self.survey.offsets(self.gate, self.leg, (117., 100.))
        with self.assertRaises(Hold):
            self.survey.offsets(station(region="fls"), self.leg)

    def test_old_estimates_recomputed_without_overwriting_or_losing_rejected_targets(self):
        report = dict(xysg=dict(legs=[self.leg], missing=[]), executable=False, scanned=0)
        self.leg["model"] = {"cases": 99}
        old = deepcopy(report)
        self.survey.offsets = Mock(return_value={"wide_entry": False, "offsets": []})
        with patch.object(mod.apc_pilots, "checked", side_effect=lambda s, d, *args: d["xysg"]["legs"]) as verifier, \
                patch.object(mod.patrol, "_pilot_model", side_effect=[{"cases": 5}, {"cases": 4}]):
            out = mod.examples(self.survey, b"source", report)
            self.assertIsNone(out[0]["issue"])
            copied = verifier.call_args.args[1]["xysg"]["legs"][0]
            self.assertEqual(copied["model"]["cases"], 5)
            self.assertEqual(copied["cross_check"]["cases"], 4)
            self.survey.blocked = {(12, 12)}
            out = mod.examples(self.survey, b"source", report)
            self.assertIn("避让", out[0]["issue"])
            self.assertEqual(verifier.call_args.args[1]["xysg"]["missing"], ["a"])
        self.assertEqual(report, old)

    def test_no_live_permissions_or_saved_game_state_in_summary(self):
        with patch.object(mod.susu, "load", return_value=self.catalog), \
                patch.object(mod.apc_local, "load", return_value=self.t), \
                patch.object(mod.apc_local, "cached", return_value=self.volumes), \
                patch.object(mod, "Survey", return_value=self.survey), \
                patch.object(mod, "origin_issue", return_value=None):
            out = mod.audit(mod.patrol.DATA/mod.apc_local.VERSION, "xysg", with_offsets=False)
            self.assertTrue(out["stations"][0]["static"])
            self.assertIsNone(out["unlocked"])
            self.assertFalse(out["executable"] or out["grounded"] or out["scanned"] or out["cost_verified"])
            self.assertNotIn("xy", out["stations"][0])

    def test_field_comparison_fails_closed_on_region_distance_or_version_mismatch(self):
        self.t.verified_folder = mod.patrol.DATA / mod.apc_local.VERSION
        self.mesh.version = "过期"
        with patch.object(self.survey, "station", return_value={}), patch.object(mod.patrol, "pilots") as read:
            for region, xy in (("fls", (100., 100.)), ("xysg", (115.01, 100.)),
                               ("xysg", (100., float("nan"))), ("xysg", (100., 100.))):
                with self.subTest(region=region, xy=xy), self.assertRaises(Hold):
                    mod.landing_review(self.survey, region, "s", xy)
            read.assert_not_called()

    def test_field_review_recomputes_both_rings_at_new_position_only(self):
        self.t.verified_folder = mod.patrol.DATA / mod.apc_local.VERSION
        self.mesh.version = mod.apc_local.VERSION
        report = dict(xysg=dict(legs=[self.leg]))
        xy = (108.52, 100.)
        probes = [dict(radius_m=0., total=1, passed=1), dict(radius_m=1.5, total=8, passed=8)]
        result = {"wide_entry": True, "offsets": probes}
        with patch.object(mod.patrol, "pilots", return_value=(b"source", report, {})), \
                patch.object(mod, "_verified_examples", return_value=([self.leg], [])), \
                patch.object(self.survey, "station", return_value=dict(static=True)) as ground, \
                patch.object(self.survey, "offsets", return_value=result) as replay:
            first = mod.landing_review(self.survey, "xysg", "s", xy)
            self.assertEqual(ground.call_args.args[0].x, xy[0])
            replay.assert_called_once_with(self.gate, self.leg, center=xy, radii=(0., 1.5))
            self.assertTrue(first["geometry_consistent"])
            self.assertFalse(first["grounded"] or first["verified"] or first["executable"] or first["scanned"])
            self.assertIsNone(first["height"])
            self.assertNotIn(str(xy[0]), str(first))
            for change in (dict(wide_entry=False), dict(offsets=probes[:1]),
                           dict(offsets=[probes[0], dict(probes[1], passed=7)])):
                replay.return_value = {**result, **change}
                self.assertFalse(mod.landing_review(self.survey, "xysg", "s", xy)["geometry_consistent"])
            report["xysg"]["legs"] = []
            self.assertIn("没有", mod.landing_review(self.survey, "xysg", "s", xy)["issue"])
            report["xysg"]["legs"] = [self.leg, self.leg]
            with self.assertRaisesRegex(Hold, "多条"):
                mod.landing_review(self.survey, "xysg", "s", xy)
