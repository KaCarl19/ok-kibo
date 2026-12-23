"""静态选中、公开示例、双档余量。全程仅使用合成目录和内存地形。"""
from dataclasses import replace
from math import dist, inf, nextafter
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from src.kibo import foot_approach as foot, foot_kernel as k
from src.kibo.habitat_patrol import Targets
from src.kibo.patrol import Route
from src.kibo.patrol_mesh import apc_observer, apc_session as session
from src.kibo.patrol_mesh.apc_entry import Capture
from src.kibo.patrol_mesh.apc_flight import Hold
from tests.test_foot_approach import CENTER, Scene


def current(scene):
    return Capture(8, 20.05, 20., scene.t.region, CENTER, scene.t.scale, True, False)


def diagnose(scene, **options):
    return foot.diagnose(scene.prepare(), scene.t.region, CENTER, target=scene.goal.sid, deadline=20.,
                         clock=lambda: 1., stopped=lambda: False, **options)


class SelectedHabitat(TestCase):
    def test_lock_farther_named_site_and_preserve_special_only(self):
        for region in ("xysg", "fls"):
            scene = Scene(region)
            close = replace(scene.goal, sid="second", x=CENTER[0]+.5/scene.t.scale)
            scene.catalog.points.append(close)
            targets = Targets()
            self.assertFalse(targets.allowed)
            fix = apc_observer.FieldSnapshot(CENTER, current(scene), True, None)
            with patch.object(foot, "prepare", return_value=scene.prepare()):
                nearest = session._field_report(fix, scene.t, scene.volumes, scene.catalog, targets, lambda: False)
                specific = session._field_report(fix, scene.t, scene.volumes, scene.catalog, targets,
                                                 lambda: False, replace(scene.goal))
            self.assertIsNone(nearest.route)
            self.assertIs(specific.point, scene.goal)
            self.assertEqual(specific.route.key, "field-preview")
            self.assertAlmostEqual(specific.route.metres, 9.69)
            self.assertFalse(targets.matches(scene.goal))

    def test_no_fallthrough_on_wrong_region_site_identity_or_position(self):
        scene = Scene()
        p = scene.goal
        for change in (dict(region="fls"), dict(name="错误"), dict(x=p.x+1.), dict(x=float("nan")),
                       dict(sid="different"), dict(sub="other"), dict(category="transfer")):
            with self.subTest(change=change), self.assertRaises(Hold):
                session._nearest(scene.catalog.points, p.region, CENTER, scene.t.scale,
                                 Targets(), replace(p, **change))
        for copy in (p, replace(p, sid="same place"), replace(p, sid="near", x=p.x+.001)):
            with self.subTest(copy=copy.sid), self.assertRaises(Hold):
                session._nearest([p, copy], p.region, CENTER, scene.t.scale, Targets(), p)
        with patch.object(session, "connected") as connect, self.assertRaises(Hold):
            session.check(None, targets=Targets(), regions=("fls",), selection=p)
        connect.assert_not_called()

    def test_no_retarget_when_selected_is_too_far_or_out_of_scope(self):
        scene = Scene(distance=101.)
        p = scene.goal
        nearby = replace(p, sid="nearer", x=CENTER[0]+30.)
        with self.assertRaisesRegex(Hold, "100 米"):
            session._nearest([p, nearby], p.region, CENTER, scene.t.scale, Targets(), p)
        wrong = Targets("500304", False, ("xysg", p.sid))
        with self.assertRaisesRegex(Hold, "指定范围"):
            session._nearest([p, nearby], p.region, CENTER, scene.t.scale, wrong, nearby)
        from src.kibo.lineage import SPECIES, attackable
        unrelated = Targets(next(code for code in SPECIES if code != p.sub and attackable(code)), False)
        with self.assertRaisesRegex(Hold, "物种范围"):
            session._nearest([nearby], p.region, CENTER, scene.t.scale, unrelated, nearby)

    def test_repeat_static_route_without_camera_or_personal_coordinates(self):
        scene = Scene()
        p = scene.goal
        folder = NS(name=session.VERSION, is_dir=lambda: True)
        terrain = scene.prepare()
        with patch.dict(session.STARTS, {(p.region, p.sid): scene.m.world(*CENTER)}, clear=True), \
             patch.object(session.susu, "load", return_value=scene.catalog), \
             patch.object(session, "load", return_value=scene.t), \
             patch.object(session, "cached", return_value=scene.volumes), \
             patch.object(foot, "prepare", return_value=terrain), \
             patch.object(session, "connected", side_effect=AssertionError("游戏连接")) as connect:
            result = session.example_route(folder, p, Targets())
            self.assertEqual(result.point, p)
            self.assertEqual(result.route.key, "sample-preview")
            self.assertEqual(result.route.points[0], result.route.points[-1])
            self.assertIn("未实走", result.summary())
            with self.assertRaises(Hold):
                session.example_route(folder, p, Targets(), stopped=lambda: True)
            scene.catalog.points[1] = replace(p, x=p.x+1.)
            with self.assertRaisesRegex(Hold, "目录"):
                session.example_route(folder, p, Targets())
            connect.assert_not_called()

    def test_example_requires_known_group_and_mesh_version(self):
        scene = Scene()
        with self.assertRaisesRegex(Hold, "公开试算"):
            session.example_route(None, scene.goal, Targets())
        with patch.dict(session.STARTS, {("xysg","group"): (1.,2.)}), self.assertRaisesRegex(Hold, "版本"):
            session.example_route(NS(name="other"), scene.goal, Targets())

    def test_cancelled_at_end_is_never_accepted(self):
        scene = Scene()
        data = scene.prepare()
        report = diagnose(scene, paired=True)
        completed = []
        def finish(*args, **kwargs):
            self.assertTrue(kwargs["paired"])
            completed.append(True)
            return report
        folder = NS(name=session.VERSION, is_dir=lambda: True)
        with patch.dict(session.STARTS, {("xysg", "group"): scene.m.world(*CENTER)}), \
             patch.object(session.susu, "load", return_value=scene.catalog), \
             patch.object(session, "load", return_value=scene.t), patch.object(session, "cached"), \
             patch.object(foot, "prepare", return_value=data), patch.object(foot, "diagnose", finish), \
             self.assertRaisesRegex(Hold, "取消"):
            session.example_route(folder, scene.goal, Targets(), stopped=lambda: bool(completed))


class PairedBrake(TestCase):
    def test_late_model_extends_both_braking_corridors(self):
        normal = k.branch((0.,0.), (30.,0.), 0.)
        delayed = k.branch((0.,0.), (30.,0.), 0., delayed=True)
        self.assertEqual(normal.end, delayed.end)
        self.assertAlmostEqual(dist((0.,0.), delayed.forward), 7.48)
        self.assertAlmostEqual(dist(delayed.end, delayed.reverse), 7.48)
        self.assertLess(delayed.gain, normal.gain)
        self.assertLess(k.RADIUS, k.WIDE)
        self.assertAlmostEqual(k.WIDE, 3.271925, places=5)
        for flag in (0, 1, None, "yes"):
            with self.assertRaises(Hold):
                k.branch((0.,0.), (30.,0.), 0., delayed=flag)

    def test_both_maps_same_heading_and_no_scan_or_permission(self):
        for region in ("xysg", "fls"):
            report = diagnose(Scene(region), paired=True)
            self.assertIsNotNone(report.line, report.summary())
            self.assertTrue(report.line.nominal_only)
            self.assertLessEqual(report.line.upper_3d_m, 82.)
            self.assertFalse(report.executable or report.scanned or report.return_verified)
            self.assertIsNone(report.grounded)
        self.assertIsNone(diagnose(Scene(), paired=1).line)

    def test_early_and_late_must_not_pick_different_offsets(self):
        original = foot._Trial.line
        def by_heading(trial, *args):
            if trial.delayed == (args[-1] == 0.):
                raise Hold("另一方向才可用")
            return original(trial, *args)
        with patch.object(foot._Trial, "line", by_heading):
            self.assertIsNotNone(diagnose(Scene()).line)
            result = diagnose(Scene(), paired=True)
            self.assertIsNone(result.line)
            self.assertEqual(result.attempts, len(k.OFFSETS))

    def test_stress_cannot_use_ordinary_success(self):
        scene = Scene(distance=18.9)
        self.assertIsNotNone(diagnose(scene).line)
        self.assertIsNone(diagnose(scene, paired=True).line)
        self.assertIsNone(diagnose(Scene(distance=95.), paired=True).line)

    def test_both_envelopes_and_82m_exactly(self):
        line = diagnose(Scene()).line
        other = replace(line, margin_m=k.EPS, upper_3d_m=82.)
        merged = foot._common(line, other)
        self.assertEqual(merged.upper_3d_m, 82.)
        self.assertEqual(merged.margin_m, k.EPS)
        for change in (dict(offset_deg=7.), dict(upper_3d_m=nextafter(82., inf)), dict(upper_3d_m=float("nan")),
                       dict(horizontal_near=True), dict(gain_m=0.), dict(margin_m=nextafter(k.EPS, 0.)),
                       dict(site="other"), dict(slope=.20001), dict(relief_m=1.01)):
            with self.subTest(change=change), self.assertRaises(Hold):
                foot._common(line, replace(other, **change))
