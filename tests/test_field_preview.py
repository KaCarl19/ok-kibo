"""原生观察 → 释放读屏 → 同目标静态步行预览。全程使用合成输入。"""
from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo import foot_approach as foot
from src.kibo.habitat_patrol import Targets
from src.kibo.patrol_mesh import apc_observer as observer, apc_session as session
from src.kibo.patrol_mesh.apc_entry import Capture
from src.kibo.patrol_mesh.apc_flight import Hold
from tests.test_foot_approach import CENTER, Scene
from tests.test_mesh_observer import sample


class FieldObservation(TestCase):
    def observe(self, *, unknown=False, edit=lambda i, item: item, field=True):
        now = [10.]
        frames = NS(wall=lambda: now[0]+.1, clock=lambda: now[0], guard=Mock(), changed=lambda: False)
        mesh = NS(world=lambda *args: args, hits=lambda *args: [(10., 0)])
        terrain = NS(region="xysg", scale=1., mesh=mesh)
        marker = observer.StationaryMarker()
        digest = b"fixed" if unknown else None
        marker.digest = digest
        sequence = []
        for i in range(14):
            item = sample(10.+i*.25)
            if unknown:
                item = replace(item, heading=None, stationary_marker=digest)
            sequence.append(edit(i, item))
        reader = NS(frames=frames, marker=marker, read=Mock(side_effect=sequence))
        with patch.object(observer.nearby_patrol, "diagnose") as self.air:
            result = observer.observe(reader, terrain, None, None, field=field,
                                      sleep=lambda _: now.__setitem__(0, now[0]+.25))
        frames.guard.assert_called_once()
        return result

    def test_unsigned_marker_never_unlocks_air_or_original_observer(self):
        result, snapshot = self.observe(unknown=True)
        self.air.assert_not_called()
        self.assertTrue(snapshot.walking)
        self.assertIsNone(snapshot.air)
        self.assertFalse(snapshot.latest.mounted)
        self.assertEqual(result["continuous_frames"], 14)
        self.assertFalse(result["executable"] or result["grounded"] or result["scanned"])
        with self.assertRaises(Hold):
            self.observe(unknown=True, field=False)

    def test_original_default_still_returns_nearby_report(self):
        _, result = self.observe(field=False)
        self.assertIs(result, self.air.return_value)

    def test_first_and_last_original_position_and_pose(self):
        def edit(i, item):
            return replace(item, fix=replace(item.fix, xy=(12.+i*.1, 12.)))
        _, snapshot = self.observe(edit=edit)
        self.assertEqual(snapshot.origin, (12., 12.))
        self.assertEqual(snapshot.latest.xy, (13.3, 12.))
        self.assertIs(snapshot.latest.mounted, False)
        self.assertIs(snapshot.air, self.air.return_value)
        self.assertNotIn("13.3", repr(snapshot))

    def test_signals_and_gaps_disable_foot_preview(self):
        for index in (0, 5, 13):
            for change in (dict(special=True), dict(label=None)):
                with self.subTest(index=index, change=change):
                    _, snapshot = self.observe(edit=lambda i, o: replace(o, **change) if i == index else o)
                    self.assertFalse(snapshot.walking)
                    if "special" in change:
                        self.assertIsNone(snapshot.air)

    def test_reject_across_last_or_first_anchor(self):
        def edit(i, item):
            x = 13. if i == 5 else 11. if i == 13 else 12.
            return replace(item, fix=replace(item.fix, xy=(x, 12.)))
        with self.assertRaisesRegex(Hold, "末帧"):
            self.observe(edit=edit)
        for field, change in (("generation", 99), ("region", "fls"), ("mounted", True)):
            def swap(i, item):
                return replace(item, fix=replace(item.fix, **{field: change})) if i == 13 else item
            with self.assertRaises(Hold):
                self.observe(edit=swap)


class FieldGeometry(TestCase):
    def snapshot(self, scene):
        latest = Capture(23, 20.05, 20., scene.t.region, CENTER, scene.t.scale, True, False)
        return observer.FieldSnapshot(CENTER, latest, True, None)

    def check_scene(self, scene, *, targets=Targets(), stopped=lambda: False, snapshot=None):
        data = scene.prepare()
        with patch.object(foot, "prepare", return_value=data):
            return session._field_report(snapshot or self.snapshot(scene), scene.t, scene.volumes,
                                         scene.catalog, targets, stopped)

    def test_both_maps_roundtrip_is_relative_and_not_an_action(self):
        for region in ("xysg", "fls"):
            scene = Scene(region)
            report = self.check_scene(scene)
            self.assertIs(report.point, scene.goal)
            self.assertEqual(report.route.region, region)
            self.assertEqual(report.route.points[0], CENTER)
            self.assertEqual(report.route.points[-1], CENTER)
            self.assertAlmostEqual(report.route.metres, 9.69)
            self.assertIn("往返", report.message)
            self.assertNotIn("4096", repr(report))
            self.assertFalse(hasattr(report, "executable"))

    def test_point_to_north_is_north_of_origin_on_map(self):
        scene = Scene()
        scene.catalog.points[1] = replace(scene.goal, x=CENTER[0], y=CENTER[1]-100.)
        report = self.check_scene(scene)
        self.assertLess(report.route.points[1][1], CENTER[1])

    def test_nearest_rejection_does_not_switch(self):
        scene = Scene()
        closer = replace(scene.goal, sid="close", x=CENTER[0]+2.)
        scene.catalog.points.append(closer)
        refused = self.check_scene(scene)
        self.assertIsNone(refused.route)
        self.assertIn("范围", refused.message)
        fixed = self.check_scene(scene, targets=Targets("500304", False, ("xysg", "group")))
        self.assertIs(fixed.point, scene.goal)

    def test_different_region_tie_absence_and_wrong_id(self):
        scene = Scene()
        for targets in (Targets("500304", False, ("fls", "group")),
                        Targets("500304", True, ("xysg", "missing"))):
            self.assertIsNone(self.check_scene(scene, targets=targets).route)
        scene.catalog.points.append(replace(scene.goal, sid="duplicate"))
        self.assertIn("同距", self.check_scene(scene).message)
        self.assertIn("100 米", self.check_scene(Scene(distance=101.)).message)

    def test_bad_pose_clock_cancellation_and_spoofed_candidate(self):
        scene = Scene()
        self.assertIsNone(self.check_scene(scene, snapshot=replace(self.snapshot(scene), walking=False)).route)
        with self.assertRaisesRegex(Hold, "停止"):
            self.check_scene(scene, stopped=lambda: True)
        with patch.object(session.time, "monotonic", side_effect=[100., 111., 111.]):
            self.assertIsNone(self.check_scene(scene).route)
        correct = self.check_scene(scene)
        self.assertIsNotNone(correct.route)
        with patch.object(foot, "diagnose", return_value=NS(code="candidate", region="fls", line=NS())):
            self.assertIsNone(self.check_scene(scene).route)

    def test_close_frame_source_before_geometry_and_cancel_discards_result(self):
        scene = Scene()
        source = NS(guard=Mock(), changed=lambda: False)
        active = []

        @contextmanager
        def connected(project, stopped):
            active.append(1)
            try:
                yield source, Mock()
            finally:
                active.pop()

        cancelled = []
        def build(*args):
            self.assertEqual(active, [])
            cancelled.append(True)

        folder = NS(name=session.VERSION, is_dir=lambda: True)
        reader = Mock()
        reader.acquire.return_value = scene.t.region
        for module, name, value in ((session, "connected", connected), (session, "Matcher", Mock()),
                                    (session, "MapData", Mock()), (session.susu, "load", Mock(return_value=scene.catalog)),
                                    (session, "FrameLocator", Mock(return_value=reader)),
                                    (session, "cached", Mock(return_value=scene.volumes)),
                                    (session, "load", Mock(return_value=scene.t)),
                                    (session.nearby_patrol, "prepare", Mock()),
                                    (session, "observe", Mock(return_value=({}, self.snapshot(scene)))),
                                    (session, "_field_report", build)):
            self.enterContext(patch.object(module, name, value))
        with self.assertRaisesRegex(Hold, "范围"):
            session.check(None, folder=folder, targets=Targets(), regions=("fls",))
        reader.acquire.reset_mock()
        progress = Mock()
        with self.assertRaisesRegex(Hold, "停止"):
            session.check(None, folder=folder, targets=Targets(), stopped=lambda: bool(cancelled),
                          progress=progress)
        self.assertEqual(reader.acquire.call_count, 2)
        self.assertTrue(all(call.kwargs.get("progress") is progress for call in reader.acquire.call_args_list))
        self.assertTrue(cancelled)
        self.assertFalse(active)
