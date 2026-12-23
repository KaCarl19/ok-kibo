"""原生连接与受阻后的公开示例。只使用内存替身和合成地形。"""
from dataclasses import replace
from math import inf
import socket
import time
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo import foot_approach as foot
from src.kibo.habitat_patrol import Targets
from src.kibo.patrol_mesh import apc_session as session
from src.kibo.patrol_mesh.apc_entry import Capture
from src.kibo.patrol_mesh.apc_flight import Hold
from src.kibo.patrol_mesh.apc_observer import FieldSnapshot
from tests.test_foot_approach import CENTER, Scene


class FrameBuffer(TestCase):
    def test_reserves_one_frame_without_changing_timeout(self) -> None:
        stream = Mock(spec=socket.socket)
        size = 1920 * 1080 * 3
        stream.getsockopt.side_effect = [4096, size]
        self.assertTrue(session._reserve_frame(stream, 1920, 1080))
        stream.setsockopt.assert_called_once_with(socket.SOL_SOCKET, socket.SO_RCVBUF, size)
        stream.settimeout.assert_not_called()
        stream.recv.assert_not_called()

    def test_refuses_bad_dimensions_and_never_shrinks(self) -> None:
        stream = Mock(spec=socket.socket)
        for width, height in ((True, 900), (0, 1080), (2**30, 1), (48, -2)):
            self.assertFalse(session._reserve_frame(stream, width, height))
        stream.getsockopt.assert_not_called()
        self.assertFalse(session._reserve_frame(None, 1920, 1080))
        stream.getsockopt.return_value = 1 << 24
        self.assertTrue(session._reserve_frame(stream, 1920, 1080))
        stream.setsockopt.assert_not_called()

    def test_os_limit_or_failure_is_not_a_capture(self) -> None:
        stream = Mock(spec=socket.socket)
        stream.getsockopt.return_value = 512
        self.assertFalse(session._reserve_frame(stream, 1280, 720))
        stream.setsockopt.side_effect = OSError("unsupported")
        self.assertFalse(session._reserve_frame(stream, 1280, 720))
        stream.recv.assert_not_called()
        stream.close.assert_not_called()


class WalkRetest(TestCase):
    def setUp(self) -> None:
        self.scene = scene = Scene(distance=30.)
        self.origin = (CENTER[0] - 64. / scene.t.scale, CENTER[1])
        scene.catalog.points[-1] = replace(scene.catalog.points[-1], x=self.origin[0], y=self.origin[1])
        self.prepared = scene.prepare()
        self.key = scene.t.region, scene.goal.sid
        self.enterContext(patch.dict(session.STARTS, {self.key: scene.m.world(*CENTER)}, clear=True))
        self.enterContext(patch.object(foot, "prepare", return_value=self.prepared))
        self.enterContext(patch.object(session, "connected", side_effect=AssertionError("不准连接")))
        self.deadline = time.monotonic() + 10.

    def test_real_kernel_preserves_rejection_and_no_field_route(self) -> None:
        scene = self.scene
        capture = Capture(8, 20.05, 20., "xysg", self.origin, scene.t.scale, True, False)
        evidence = FieldSnapshot(self.origin, capture, True, None)
        with patch.object(foot, "diagnose", wraps=foot.diagnose) as verify:
            result = session._field_report(evidence, scene.t, scene.volumes, scene.catalog, Targets(), lambda: False)
        self.assertIn("挑战或奇波对决", result.message)
        self.assertIn("前往起点的路径未核实", result.summary())
        self.assertEqual(result.example, scene.goal)
        self.assertIsNone(result.route)
        self.assertIsNone(result.point)
        self.assertEqual(verify.call_count, 2)
        self.assertTrue(verify.call_args.kwargs["paired"])
        self.assertEqual(verify.call_args.args[2], CENTER)
        self.assertEqual(verify.call_args.kwargs["target"], scene.goal.sid)
        self.assertEqual(verify.call_args.kwargs["deadline"], verify.call_args_list[0].kwargs["deadline"])
        self.assertIsNone(session._field_report(replace(evidence, walking=False), scene.t, scene.volumes,
                                               scene.catalog, Targets(), lambda: False).example)

    def test_no_switch_across_map_species_or_selected_site(self) -> None:
        point = self.scene.goal
        for other in (replace(point, sid="different"), replace(point, region="fls"), replace(point, x=1.)):
            self.assertIsNone(session._walk_example(self.prepared, self.origin, Targets(), other,
                                                     lambda: False, self.deadline))
        for targets in (Targets("500304", False, ("xysg", "different")), Targets("500064")):
            self.assertIsNone(session._walk_example(self.prepared, self.origin, targets, None,
                                                     lambda: False, self.deadline))
        with patch.dict(session.STARTS, {("fls", point.sid): (0., 0.)}, clear=True):
            self.assertIsNone(session._walk_example(self.prepared, self.origin, Targets(), None,
                                                     lambda: False, self.deadline))

    def test_stale_or_cancelled_cannot_propose_a_start(self) -> None:
        for end in (0., inf, float("nan")):
            with self.assertRaises(Hold):
                session._walk_example(self.prepared, self.origin, Targets(), None, lambda: False, end)
        for cancelled in (Mock(return_value=True), Mock(side_effect=[False, True])):
            with patch.object(foot, "diagnose") as trial, self.assertRaises(Hold):
                session._walk_example(self.prepared, self.origin, Targets(), None, cancelled, self.deadline)
            self.assertEqual(trial.call_count, cancelled.call_count - 1)

    def test_no_proposal_when_source_changes_or_either_model_fails(self) -> None:
        with patch.object(foot, "diagnose", return_value=foot.FootReport("blocked", "延迟档起点/缺面")):
            self.assertIsNone(session._walk_example(self.prepared, self.origin, Targets(), None,
                                                     lambda: False, self.deadline))
        with patch.dict(session.STARTS, {self.key: (0., float("nan"))}), self.assertRaises(Hold):
            session._walk_example(self.prepared, self.origin, Targets(), None, lambda: False, self.deadline)
        self.scene.catalog.points.clear()
        with self.assertRaisesRegex(Hold, "目录"):
            session._walk_example(self.prepared, self.origin, Targets(), None, lambda: False, self.deadline)
