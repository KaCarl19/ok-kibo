import json
import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

from apmap.bsm.kibo_catch import CatchFrame
from src.kibo.camera import EncounterPort
from src.kibo.capture_cards import Card
if __package__:
    from .card_fixtures import inventory
else:
    from card_fixtures import inventory
from src.kibo.encounter import Sight, map_checked
from src.kibo.habitat_patrol import (Assignment, LineOption, ScanCoverage, Survey, Targets, Trial,
                                     landing_candidate, rehearse, rehearse_arrivals, safe_path, scan_starts,
                                     select_lines, simulate_line)
from src.kibo.map_service import MapService
from src.kibo.patrol import Hold, VERSION
from src.kibo.patrol_mesh.apc_flight import Terrain, coordinate
from src.kibo.patrol_mesh.apc_network import pixel


def site(code="500043", name="小浮蝶", region="fls", uid="site"):
    return SimpleNamespace(category="kiboHabitat", region=region, sid=uid, name=name, sub=code, x=300., y=310.)


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.point = site()
        self.policy = Targets("500045", True)
        self.special = Sight(1, 2, "fls", "site", "spawn", "target", "500043", 10., kind="异色",
                             locked=True, world=True, at_site=True, passive_team=True, no_pending_damage=True,
                             non_damaging=True, aimed=True, bag_space=True, free_cards=2,
                             wheel=inventory((Card("a", "standard", 1, 2), Card("b", "standard", 1, 1),
                                              Card("c", "standard", 2, 5), Card("d", "gold", 3, 5),
                                              Card("e", "rainbow", 4, 99)), "a"))

    def test_attack_scope_never_limits_special_search(self):
        self.assertEqual(rehearse(Targets(), self.point), (None, "capture", None, None, None))
        self.assertFalse(Targets("500045").matches(self.point))
        self.assertEqual(rehearse(self.policy, self.point), ("attack", "capture", None, None, None))
        self.assertFalse(Targets("500045", True, ("xysg", "site")).matches(self.point))
        other = site("500516", "木兜兜")
        self.assertEqual(rehearse(self.policy, other)[:2], (None, "capture"))
        self.assertFalse(self.policy.matches(site(name="其他")))
        with self.assertRaises(ValueError):
            self.policy.encounter(site(name="其他"), 1, 2)
        with self.assertRaises(Hold):
            Targets("unknown")

    def test_cross_species_special_only_and_failed_aim(self):
        encounter = self.policy.encounter(self.point, 1, 2)
        sight = replace(self.special, species="500516", kind="星彩")
        self.assertEqual(encounter.intent(sight, 10.), "capture")
        for change in (dict(kind="ordinary"), dict(locked=False), dict(free_cards=0), dict(aimed=False),
                       dict(bag_space=False), dict(frame=9.7), dict(site="wrong"), dict(epoch=4)):
            self.assertIsNone(encounter.intent(replace(sight, **change), 10.))

    def pending(self):
        encounter = self.policy.encounter(self.point, 1, 2)
        self.now = 10.

        def read():
            self.now += .08
            return replace(self.special, frame=self.now)

        port = EncounterPort(encounter, read, lambda: self.now, lambda: True)
        self.addCleanup(port.stop)
        self.assertEqual([port.step() for _ in range(3)], [None, None, "capture"])
        self.assertIsNone(port.step())
        self.assertEqual(port.events, ["capture"])
        return port

    def test_catch_receipt_must_be_new_and_bound(self):
        port = self.pending()
        result = CatchFrame(True, True, "异色", "异色小浮蝶")
        self.assertFalse(port.catch_result(self.special.identity, result, 10.))
        for bad in (replace(result, name="异色浮蝶"), replace(result, is_special=False), replace(result, prefix="星彩")):
            self.assertFalse(port.catch_result(self.special.identity, bad, self.now))
        self.assertFalse(port.catch_result(self.special.identity, result, self.now))
        self.now += .05
        self.assertFalse(port.catch_result(replace(self.special, target="other").identity, result, self.now))
        self.assertTrue(port.catch_result(self.special.identity, result, self.now))
        self.assertFalse(port.catch_result(self.special.identity, result, self.now))
        self.assertTrue(port.encounter.closed)

    def test_switch_during_pending_cancels_old_receipt(self):
        for change in (dict(region="xysg"), dict(epoch=3), dict(session=2), dict(site="other"),
                       dict(target="another"), dict(spawn="another"), dict(locked=False),
                       dict(session=True), dict(epoch=2.), dict(wheel=None), dict(kind="ordinary")):
            port = self.pending()
            self.now += .08
            port.read_frame = lambda: replace(self.special, frame=self.now, **change)
            self.assertIsNone(port.step())
            self.assertTrue(port.encounter.closed)
            self.assertIsNone(port.encounter.pending)
            self.assertIsNone(EncounterPort._owner)
            self.assertEqual(port.encounter.throws, 1)
            self.assertFalse(port.receipt(self.special.identity, "caught", self.now))

    def test_waiting_cannot_reuse_frame_or_accept_mixed_identity(self):
        port = self.pending()
        for change in (dict(session=True), dict(epoch=2.), dict(session=1.)):
            self.assertFalse(port.receipt(replace(self.special, **change).identity,"caught",self.now+.01))
        port.read_frame = lambda: replace(self.special, frame=self.now)
        self.assertIsNone(port.step())
        self.assertTrue(port.encounter.closed)
        self.assertIsNone(EncounterPort._owner)
        self.assertFalse(port.receipt(self.special.identity, "escaped", self.now+.08))

    def test_receipt_rechecks_session_after_clock(self):
        port = self.pending()
        def clock():
            port.active = lambda: False
            return self.now + .01
        port.clock = clock
        self.assertFalse(port.receipt(self.special.identity, "caught", self.now+.01))
        self.assertTrue(port.encounter.closed)
        self.assertIsNone(EncounterPort._owner)

    def test_failed_session_check_releases_owner(self):
        for method in ("step", "receipt"):
            port = self.pending()
            port.active = lambda: 1/0
            with self.assertRaises(ZeroDivisionError):
                if method == "step":
                    port.step()
                else:
                    port.receipt(self.special.identity, "caught", self.now)
            self.assertTrue(port.encounter.closed)
            self.assertIsNone(EncounterPort._owner)

    def test_malformed_policy_or_evidence(self):
        for args in ((None,), ("", 0), ("500045", True, []), ("500045", True, ("fls", 3))):
            with self.assertRaises(Hold):
                Targets(*args)
        for change in (dict(kind=[]), dict(species=[])):
            encounter = self.policy.encounter(self.point, 1, 2)
            self.assertIsNone(encounter.observe(replace(self.special, **change), 10.))
            self.assertTrue(encounter.protected)

    def test_timeout_and_unrelated_receipt_close_port(self):
        port = self.pending()
        self.now += 8.1
        self.assertFalse(port.receipt(self.special.identity, "caught", self.now-.2))
        self.assertTrue(port.encounter.closed)
        port = self.pending()
        self.assertFalse(port.receipt(self.special.identity, "defeated", self.now))
        self.assertTrue(port.encounter.closed)

    def test_generation_loss_and_capture_timestamp(self):
        marks = SimpleNamespace(marks=lambda *args, **kwargs: [])
        service = MapService(marks=marks)
        service._child_session = True
        service._generation = 2
        fix = SimpleNamespace(region="fls", x=300., y=310., score=1., provisional=False)
        event = (2, fix, "已定位", 1., 10., None)
        with patch("src.kibo.map_service.time.time", return_value=1000.):
            service._apply("frame", event)
            self.assertIsNone(map_checked(self.special, service, self.point, 1000.))
            service._apply("frame", (*event, 999.9, False))
            self.assertIsNotNone(map_checked(self.special, service, self.point, 1000.))
            self.assertIsNone(map_checked(self.special, service, self.point, 1000.3))
            service._apply("frame", (*event, 999.9, True))
            self.assertIsNone(service.fix_frame_at)
            service._apply("frame", (*event, 999.9, False))
            service._next_generation()
            self.assertIsNone(service.fix_frame_at)


class AirChecks(unittest.TestCase):
    def setUp(self):
        mesh = SimpleNamespace(map_params=(0., 0., 8192.), region="fls", hits=lambda *args: [(10., 0)],
                               levels=lambda *args: (10.,),
                               world=lambda east, south: (np.float64(east-4096.), np.float64(4096.-south)))
        self.terrain = Terrain(mesh, lambda *args: [(10., 90.)], lambda *args: True)
        self.origin = pixel(mesh, (-12., 4.))
        self.leg = dict(entry=dict(station="gate", y=30.), route=[(0, 0), (1, 0)],
                        visits=[dict(node=(1, 0), ids=["site"])], spans=[(0, 1, 30.)])

    def test_entire_entry_diagonal_corner_and_terminal_segment(self):
        self.assertTrue(safe_path(self.terrain, set(), self.origin, [(3, 0)]))
        self.assertFalse(safe_path(self.terrain, {(1, 0)}, self.origin, [(3, 0)]))
        self.assertFalse(safe_path(self.terrain, {(0, 1)}, self.origin, [(0, 0), (1, 1)]))
        touched = pixel(self.terrain.mesh, (-2., 4.))
        self.assertFalse(safe_path(self.terrain, {(0, 0)}, self.origin, [(-1, 0)], touched))

    def test_alternative_entry_per_station_and_component(self):
        cells = {(index, 0): (26., 40.) for index in range(4)}
        groups = {key: 1 for key in cells}
        station = dict(category="transfer", sub="transfer", x=self.origin[0], y=self.origin[1], region="fls")
        catalog = SimpleNamespace(points=[SimpleNamespace(sid=sid, **station) for sid in ("one", "two")])
        with patch("src.kibo.habitat_patrol.entrance", side_effect=[28., 34., 32., 27.]*2):
            starts = tuple(scan_starts(self.terrain, catalog, cells, groups, set(), lambda: False))
        self.assertEqual(len(starts), 8)
        self.assertEqual(len(set(starts)), len(starts))
        self.assertFalse(tuple(scan_starts(self.terrain, catalog, cells, groups, {(-1, 0)}, lambda: False)))

    def test_all_levels_and_altitudes_checked_separately(self):
        sites = {"site": (73., 4.)}
        low = ScanCoverage(self.terrain.mesh, {(0, 0)}, set(), sites, lambda: False)
        self.assertEqual(low.at((0, 0), 30.), {"site"})
        self.assertEqual(low.at((0, 0), 40.), set())
        self.terrain.mesh.levels = lambda *args: (10., 100.)
        layers = ScanCoverage(self.terrain.mesh, {(0, 0)}, set(), sites, lambda: False)
        self.assertFalse(layers.at((0, 0), 30.))
        with self.assertRaises(Hold):
            ScanCoverage(self.terrain.mesh, {(0, 0)}, set(), sites, lambda: True)

    def test_simulated_motion_and_ground_are_mandatory(self):
        def simulate(**options):
            return simulate_line(self.terrain, self.origin, self.leg, "诊断", lambda: False, **options)

        self.assertEqual(simulate(blocked=set(), target=(12., 4.)).passed, 9)
        self.assertEqual(simulate(blocked=set(), target=(25., 4.)).passed, 0)
        with patch("src.kibo.habitat_patrol.safe_path", return_value=True):
            failure = simulate(blocked={(-1, 0)})
            self.assertEqual(failure.passed, 0)
            self.assertIn("模拟位移", failure.reason)
        last = pixel(self.terrain.mesh, (28., 4.))
        failure = simulate(blocked={(2, 0)}, approach=last)
        self.assertIn("避让区", failure.reason)

    def test_entry_and_cruise_are_distinct_no_duplicate_or_incomplete_claims(self):
        sites = {"one": (12., 4.), "two": (13., 4.)}
        choices = [LineOption("gate", 30., [(0, 0), (1, 0)], frozenset(sites), (None,), 36., {})]*2
        with patch("src.kibo.habitat_patrol.verify") as verify, patch("src.kibo.habitat_patrol.simulate_line",
                side_effect=[Trial("断档", 1, 0, 9, 9, ""), Trial("通过", 1, 1, 9, 9, "")]) as sim:
            result = select_lines(self.terrain, None, None, sites, {"gate": self.origin}, {}, choices, False,
                                  lambda: False, blocked=set())
        self.assertEqual(sim.call_count, 2)
        leg, = verify.call_args.args[-1]["legs"]
        self.assertEqual(leg["entry"]["y"], 30.)
        self.assertEqual(leg["spans"], [(0, 1, 36.)])
        self.assertEqual(result[0].covered, ("one", "two"))


class SurveyTests(unittest.TestCase):
    def test_arrivals_require_complete_near_route_and_unique_site(self):
        trial = Trial("近距", 1, 1, 9, 9, "", SimpleNamespace(region="fls"), ("site",), True)
        rows = [Assignment(site()), Assignment(site(region="xysg"))]
        failed = [replace(trial, **change) for change in (dict(near=False), dict(prefix=0), dict(passed=8),
                  dict(passed=8, attempts=8), dict(reason="失败"), dict(covered=("unknown",)))]
        self.assertEqual(rehearse_arrivals(Targets(), rows, failed), {})
        with patch("src.kibo.habitat_patrol.rehearse", wraps=rehearse) as simulate:
            result = rehearse_arrivals(Targets("500045", True), rows, [trial, trial])
            self.assertEqual(result, {("fls", "site"): ("attack", "capture")})
            self.assertEqual(simulate.call_count, 1)
        self.assertEqual(rehearse_arrivals(Targets(), [Assignment(site(name="未知"))], [trial]), {("fls", "site"): None})

    def test_single_node_with_fallback_endpoint(self):
        terrain = SimpleNamespace(region="fls", mesh=SimpleNamespace(map_params=(0., 0., 8192.)))
        options = [("gate", 25., [(0, 0)], {"site"}, [(4105., 4092.), (4107., 4092.)])]
        failed = Trial("近距", 1, 1, 8, 9, "末段失败")
        with patch("src.kibo.habitat_patrol.verify") as verify, patch("src.kibo.habitat_patrol.simulate_line",
                side_effect=[failed, replace(failed, passed=9, reason="")]) as simulate:
            results = select_lines(terrain, None, None, {"site"}, {"gate": (4090., 4090.)}, {}, options, True, lambda: False)
            self.assertEqual(simulate.call_count, 2)
            self.assertEqual(results[0].alternative.points[-1], (4107., 4092.))
            verify.assert_called_once()

    def test_terminal_failure_does_not_count_as_pass(self):
        def fail_after_scan(*args, **kwargs):
            yield 1, 1., 1.
            raise Hold("末段失败")

        leg = dict(visits=[dict(node=(1, 2))])
        with patch("src.kibo.habitat_patrol.traverse", fail_after_scan):
            result = simulate_line(None, None, leg, "模拟", lambda: False)
            self.assertEqual((result.stops, result.prefix, result.passed, result.attempts), (1, 1, 0, 9))
            with self.assertRaises(Hold):
                simulate_line(None, None, leg, "模拟", lambda: True)

    def test_approach_requires_all_ground_points(self):
        mesh = SimpleNamespace(map_params=(0., 0., 8192.))
        profile = SimpleNamespace(start=1., vertical=((0., 50.),))
        terrain = SimpleNamespace(mesh=mesh, profile=lambda *args: profile)

        def ground(point):
            self.assertTrue(coordinate(point))
            return 1.

        terrain.ground = ground
        self.assertTrue(landing_candidate(terrain, (4., 4.), 25., (np.float64(5.), np.float64(4.))))
        self.assertFalse(landing_candidate(terrain, (4., 4.), 25., (15., 4.)))
        self.assertFalse(landing_candidate(terrain, (4., 4.), 44., (5., 4.)))
        terrain.ground = lambda point: 2. if point[0] > 4101 else 1.
        self.assertFalse(landing_candidate(terrain, (4., 4.), 25., (5., 4.)))

    def test_manifest_integrity_and_changed_source(self):
        catalog = SimpleNamespace(points=[])
        data = dict(version=VERSION, executable=False)
        for region in ("xysg", "fls"):
            catalog.points.extend([site(region=region), site(region=region, uid="missing"),
                                   SimpleNamespace(region=region, category="transfer", sub="transfer", sid="gate", x=2., y=3.)])
            leg = dict(entry=dict(station="gate"), route=[[1, 2]], visits=[dict(node=[1, 2], ids=["site"])])
            data[region] = dict(region=region, legs=[leg], missing=["missing"])
        with TemporaryDirectory() as work:
            folder = Path(work) / VERSION
            folder.mkdir()
            path = folder / "apc-network.json"
            path.write_text(json.dumps(data), encoding="utf8")
            plan = Survey(folder, catalog)
            self.assertEqual(len(plan.assignments), 4)
            self.assertEqual(sum(bool(row.line) for row in plan.assignments), 2)
            data["fls"]["missing"].clear()
            path.write_text(json.dumps(data), encoding="utf8")
            with self.assertRaises(Hold):
                Survey(folder, catalog)
            with self.assertRaisesRegex(Hold, "路网已更新"):
                plan.check(("fls",), lambda: False, lambda *_: None)

    def test_dialog_family_and_site_selection(self):
        from PySide6.QtWidgets import QApplication
        from src.ui.HabitatDialog import HabitatDialog
        from src.ui.PatrolTab import Preview
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            app = QApplication.instance() or QApplication([])
            plan = SimpleNamespace(assignments=[Assignment(site()), Assignment(site("500045", "幻蝶", uid="other"))])
            dialog = HabitatDialog(None, plan, Preview())
            from PySide6.QtCore import QEvent
            self.addCleanup(app.sendPostedEvents, None, QEvent.DeferredDelete)
            self.addCleanup(dialog.deleteLater)
            self.assertIn("不会使用彩色星结卡", dialog.card_notice.text())
            dialog.show()
            app.processEvents()
            self.assertFalse(dialog.practice.isVisible())
            dialog.switch_mode(True)
            app.processEvents()
            self.assertTrue(dialog.practice.isVisible())
            self.assertTrue(dialog.card_notice.isVisible())
            self.assertLess(dialog.card_notice.geometry().bottom(), dialog.practice.geometry().top())
            dialog.species.setCurrentIndex(dialog.species.findData("500045"))
            dialog.filter.setCurrentIndex(1)
            self.assertEqual(dialog.groups.count(), 2)
            dialog.site.setCurrentIndex(1)
            self.assertEqual(dialog.groups.count(), 1)
            dialog.rehearse_group()
            self.assertIn("模拟通过", dialog.status.text())
            dialog.family.setChecked(False)
            self.assertEqual(dialog.visible_rows[0].point.name, "幻蝶")
            dialog.close()
            app.processEvents()
