"""试走闭环的离线联测。不向真实助手、游戏或用户目录发送请求。"""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
import json
import math
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch

from src.kibo import ai_control, camera, camera_agent, foot_walk, patrol, walk_session as live
from src.kibo.habitat_patrol import Targets
from src.kibo.patrol_mesh import apc_observer, apc_session
from src.kibo.patrol_mesh.apc_entry import Capture
from src.kibo.patrol_mesh.apc_flight import Hold
from tests.test_foot_approach import CENTER, Scene, query


def source() -> NS:
    return NS(session=17, source=(20, 30.), generation=21, window=(100, 1280, 720),
              changed=lambda: False, guard=Mock())


def active() -> bool:
    return False


class ReviewTests(TestCase):
    def setUp(self) -> None:
        self.enterContext(patch.object(live, "_latest", None))
        self.scene = Scene()
        self.geometry = self.scene.prepare()
        self.sample = query(self.geometry, target=self.scene.goal.sid, paired=True)
        route = apc_session._preview(self.sample, self.scene.goal, CENTER, self.scene.t.scale)
        self.report = apc_session.FieldReport("本次", None, route, self.scene.goal)
        self.frames = source()
        self.targets = Targets()
        self.day = live.game_day()

    def remember(self) -> None:
        live.remember(self.report, self.targets, self.frames, self.day)

    def test_one_registration_one_attempt_and_exact_original(self) -> None:
        self.remember()
        with self.assertRaises(Hold):
            live.consume(replace(self.report), self.targets)
        with self.assertRaises(Hold):
            live.consume(self.report, self.targets)
        self.remember()
        review = live.consume(self.report, self.targets)
        review.verify(self.frames)
        with self.assertRaises(Hold):
            live.consume(self.report, self.targets)
        with self.assertRaises(Hold):
            review.verify(NS(session=17, source=(20, 31.), window=self.frames.window))
        with self.assertRaises(Hold):
            review.verify(NS(session=17, source=self.frames.source, window=(101, 1280, 720)))

    def test_old_day_wrong_scope_and_examples(self) -> None:
        for key in ("sample-preview", "drawn-preview", "egg-preview", "air-preview"):
            attempt = replace(self.report, route=replace(self.report.route, key=key))
            live.remember(attempt, self.targets, self.frames, self.day)
            with self.assertRaises(Hold):
                live.consume(attempt, self.targets)
        self.remember()
        with self.assertRaises(Hold):
            live.consume(self.report, Targets(family=True))
        self.remember()
        with patch.object(live, "game_day", return_value="next"), self.assertRaises(Hold):
            live.consume(self.report, self.targets)
        for now, should_pass in ((9., False), (130., True), (130.001, False)):
            with patch.object(live, "monotonic", return_value=10.):
                self.remember()
            with patch.object(live, "monotonic", return_value=now):
                if should_pass:
                    self.assertIs(live.consume(self.report, self.targets).report, self.report)
                else:
                    with self.assertRaises(Hold):
                        live.consume(self.report, self.targets)

    def test_paired_terrain_both_directions_and_changed_path(self) -> None:
        self.remember()
        review = live.consume(self.report, self.targets)
        self.assertEqual(live.paired_line(review, self.geometry, CENTER, active), self.sample.line)
        with self.assertRaisesRegex(Hold, "离开"):
            live.paired_line(review, self.geometry, (4106., 4096.), active)
        changed = replace(review.route, points=(CENTER, (CENTER[0], CENTER[1] + 19.), CENTER))
        with self.assertRaisesRegex(Hold, "已变"):
            live.paired_line(replace(review, route=changed), self.geometry, CENTER, active)
        with self.assertRaises(Hold):
            live.paired_line(review, self.geometry, CENTER, lambda: True)

    def test_static_check_rejects_heading_flip_pitch_and_duplicate(self) -> None:
        clock = NS(now=10.)
        self.frames.clock = lambda: clock.now
        self.frames.wall = lambda: clock.now + .05
        self.frames.generation = 21
        position = (CENTER[0] + .5, CENTER[1])
        fix = Capture(21, 10.04, 10., "xysg", position, self.scene.t.scale, True, False)
        obs = apc_observer.Observation(fix, 359., "步行提示", False, .04)
        frames = [replace(obs, heading=1. if i % 2 else 359.,
                          fix=replace(fix, frame=10.+i/4, received=10.04+i/4)) for i in range(13)]
        def advance(_: float) -> None:
            clock.now += .25
        with patch.object(live, "sleep", advance):
            for bad in (None, replace(frames[6], heading=179.), replace(frames[6], special=True),
                        replace(frames[6], label=None), frames[5], replace(frames[6], heading=None)):
                clock.now = 10.
                sequence = frames.copy()
                if bad is not None:
                    sequence[6] = bad
                reader = NS(frames=self.frames, read=Mock(side_effect=sequence))
                if bad is None:
                    self.assertIs(live.stationary(reader, self.scene.t, Mock()), frames[-1].fix)
                else:
                    with self.assertRaises(Hold):
                        live.stationary(reader, self.scene.t, Mock())

    def test_identity_and_frame_boundaries(self) -> None:
        fix = Capture(21, 10.04, 10., "xysg", CENTER, self.scene.t.scale, True, None)
        live.check_fix(fix, "xysg", 21, 10.65, None, 0.)
        for changes in (dict(generation=True), dict(scale=.55), dict(valid=False), dict(mounted=False),
                        dict(received=10.16), dict(region="fls"), dict(xy=(float("nan"), 0.))):
            with self.assertRaises(Hold):
                live.check_fix(replace(fix, **changes), "xysg", 21, 10.5, None, 10.)
        for heading in (None, 360., -1., math.nan, True):
            with self.assertRaises(Hold):
                live.check_fix(fix, "xysg", 21, 10.5, None, heading)
        with self.assertRaises(Hold):
            live.check_fix(fix, "xysg", 21, 10.5, fix, 0.)
        with self.assertRaises(Hold):
            live.check_fix(fix, "xysg", 21, 10.65001, None, 0.)

    def test_pre_turn_frame_consumed_and_subsequent_jump(self) -> None:
        anchor = Capture(21, 9.04, 9., "xysg", CENTER, self.scene.t.scale, True, False)
        self.frames.clock = lambda: 10.
        self.frames.wall = lambda: 10.5
        self.frames.read = Mock(return_value=(object(), 10., 10., .04))
        fix = replace(anchor, received=10.04, frame=10., mounted=None)
        shifted = replace(fix, received=10.34, frame=10.3, xy=(4100., 4096.))
        reader = NS(frames=self.frames, _locate=Mock(side_effect=[(fix, 60., None), (shifted, 60., None)]))
        readings = live.Readings(reader, NS(check=Mock(return_value=lambda: 10.5)), anchor, Mock())
        first = readings.read()
        self.assertIs(readings.take(), first)
        with self.assertRaisesRegex(Hold, "变化过大"):
            readings.take()
        self.assertIsNone(readings.ready)
        self.assertEqual(self.frames.read.call_count, 2)


class BridgeTests(TestCase):
    def setUp(self) -> None:
        from tests.test_foot_walk import World
        self.enterContext(patch.object(live, "_latest", None))
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.directory = self.root / "user_data" / "ai_control"
        self.folder = self.root / "user_data" / "terrain_local" / patrol.VERSION
        self.folder.mkdir(parents=True)
        self.directory.mkdir()
        configs = self.root / "configs"
        configs.mkdir()
        self.config = dict(auto=True, risk=True, paid=False, folder="user_data/ai_control")
        device = dict(interaction="ChildSession", capture="ChildSession")
        (configs / "devices.json").write_text(json.dumps(device), encoding="utf8")
        (configs / "AIControlTask.json").write_text(json.dumps(self.config), encoding="utf8")
        settings = NS(AUTO="auto", RISK="risk", PAID="paid", DIR="folder")
        self.frames = source()
        self.world = World(90., 9., 0., CENTER)
        self.world.now = 100.
        self.frames.clock = self.frames.wall = self.world.clock
        self.session = dict(pid=os.getpid(), token="synthetic", hwnd=0, child_guard_v1=True,
                            supports_ttl=True, allow_paid=False)
        (self.directory / "session.json").write_text(json.dumps(self.session), encoding="utf8")
        self.info = dict(ok=True, session=17, version=camera_agent.VERSION, admin=True, held=[], precise_timer_v1=True,
                         window_guard_v1=True, walk_guard_v1=True)
        self.channel = NS(sock=object(), call_bound=Mock(side_effect=self.respond))
        self.task = NS(_ai_token="synthetic", _ai_child=self.channel, _child_readonly=False, enabled=True,
                       held=set(), allow_paid=False, directory=self.directory, config=self.config, exit_is_set=active)
        self.task.executor = NS(current_task=self.task, onetime_tasks=[self.task], exit_event=NS(is_set=active),
                                get_task_by_class_name=Mock(return_value=self.task))
        manager = NS(executor=self.task.executor, uses_child_session=lambda: True)
        self.enterContext(patch.dict(sys.modules, {"ok": NS(og=NS(device_manager=manager)),
                                                  "src.tasks.AIControlTask": settings}))
        self.enterContext(patch.object(patrol, "DATA", self.root / "user_data"))
        self.enterContext(patch.object(ai_control, "DEFAULT_DIR", self.directory))
        self.enterContext(patch.object(camera, "time", NS(monotonic=self.world.clock, sleep=self.world.sleep)))
        self.enterContext(patch.object(live, "monotonic", self.world.clock))
        self.geometry = Scene()
        data = self.geometry.prepare()
        result = query(data, target=self.geometry.goal.sid, paired=True)
        route = apc_session._preview(result, self.geometry.goal, CENTER, self.geometry.t.scale)
        self.report = apc_session.FieldReport("本次", None, route, self.geometry.goal)
        self.targets = Targets()
        self.frames.read = self.capture
        self.reader = NS(frames=self.frames, acquire=Mock(return_value="xysg"), _locate=self.locate)
        self.anchor = Capture(21, 99.5, 99.48, "xysg", CENTER, self.geometry.t.scale, True, False)
        self.ocr = NS(warm=Mock(), check=Mock(return_value=self.world.clock), close=Mock())
        self.enterContext(patch.object(apc_session, "connected", return_value=nullcontext((self.frames, Mock()))))
        self.enterContext(patch.object(apc_observer, "FrameLocator", return_value=self.reader))
        self.enterContext(patch("apmap.bsm.locator.Matcher"))
        self.enterContext(patch("apmap.bsm.mapdata.MapData"))
        self.enterContext(patch.object(live, "WalkOCR", return_value=self.ocr))
        self.enterContext(patch.object(live, "prepare", return_value=data))
        self.enterContext(patch.object(live, "stationary", return_value=self.anchor))
        self.commands: list[str] = []
        self.progress = Mock()
        self.cancelled = False

    def capture(self) -> tuple[object, float, float, float]:
        self.world.sleep(.01)
        return object(), self.world.clock(), self.world.clock(), .01

    def locate(self, frame: object, wall: float, stamp: float, *, warming: bool) -> tuple:
        self.assertFalse(warming)
        x, y, heading = self.world.fix()
        fix = replace(self.anchor, xy=(x, y), mounted=None, frame=wall, received=self.world.clock())
        return fix, heading, None

    def respond(self, connection: object, command: str, **kwargs: object) -> dict:
        self.assertIs(connection, self.channel.sock)
        if command == "ping":
            return self.info
        self.commands.append(command)
        if command == "release_all":
            return dict(ok=True)
        self.assertIs(kwargs["walk_v1"], True)
        self.assertEqual(kwargs["expected_window"], list(self.frames.window))
        self.assertLess(self.world.now, kwargs["expires"])
        self.assertLessEqual(kwargs["expires"], self.world.now + .65)
        if command == "tap":
            self.world.hold(kwargs["key"], kwargs["seconds"])
            return dict(ok=True, walk_guard_v1=True, held_seconds=kwargs["seconds"])
        self.assertEqual(command, "move_relative")
        self.world.turn(kwargs["dx"])
        return dict(ok=True, walk_guard_v1=True)

    def attempt(self) -> str:
        live.remember(self.report, self.targets, self.frames, live.game_day())
        return camera.try_walk_segment(self.root, self.folder, self.report, self.targets,
                                       stopped=lambda: self.cancelled, progress=self.progress)

    def test_full_simulated_round_trip_closes_reader_and_cannot_be_replayed(self) -> None:
        result = self.attempt()
        self.assertIn("往返完成", result)
        self.assertIn("尚未扫描", result)
        self.assertEqual(self.commands[-1], "release_all")
        self.assertEqual(self.commands.count("release_all"), 1)
        self.assertGreater(self.ocr.check.call_count, 3)
        self.ocr.close.assert_called_once()
        before = self.channel.call_bound.call_count
        with self.assertRaises(Hold):
            camera.try_walk_segment(self.root, self.folder, self.report, self.targets,
                                    stopped=active, progress=self.progress)
        self.assertEqual(self.channel.call_bound.call_count, before)

    def test_busy_changed_session_and_unconfirmed_helper_do_not_issue_actions(self) -> None:
        for change in (dict(version=5), dict(session=True), dict(admin=False), dict(held=[1]),
                       dict(window_guard_v1=False), dict(precise_timer_v1=False), dict(walk_guard_v1=False)):
            with patch.dict(self.info, change), self.assertRaises(Hold):
                self.attempt()
        with patch.object(self.task.executor, "exclusive_owner", "other", create=True), self.assertRaises(Hold):
            self.attempt()
        with patch.dict(self.config, dict(paid=True)), self.assertRaises(Hold):
            self.attempt()
        with patch.object(self.task, "_preview_binding", object(), create=True), self.assertRaises(Hold):
            self.attempt()
        with ai_control.lock(self.directory / "client.lock"), self.assertRaises(Hold):
            self.attempt()
        for name in ("cmd.json", "cmd.claim"):
            path = self.directory / name
            path.touch()
            with self.assertRaises(Hold):
                self.attempt()
            path.unlink()
        self.assertFalse(self.commands)

    def test_dropped_reply_never_reissues_the_first_step(self) -> None:
        def fail_once(connection: object, command: str, **kwargs: object) -> dict:
            answer = self.respond(connection, command, **kwargs)
            if command == "tap":
                raise camera_agent.ChildInputError("test")
            return answer
        self.channel.call_bound.side_effect = fail_once
        with self.assertRaisesRegex(Hold, "禁止重放"):
            self.attempt()
        self.assertEqual(self.commands, ["tap", "release_all"])
        self.ocr.close.assert_called_once()

    def test_cancel_at_last_preflight_or_torn_session(self) -> None:
        def stop() -> float:
            self.cancelled = True
            return self.world.now
        self.ocr.check.return_value = stop
        with self.assertRaises(Hold):
            self.attempt()
        self.assertFalse(self.commands)
        self.cancelled = False
        def lost() -> float:
            (self.directory / "session.json").write_text("{}", encoding="utf8")
            return self.world.now
        self.ocr.check.return_value = lost
        with self.assertRaises(Hold):
            self.attempt()
        self.assertFalse(self.commands)

    def test_stop_on_special_and_no_input_if_unbound(self) -> None:
        self.ocr.check.side_effect = Hold("出现疑似特殊图标")
        with self.assertRaisesRegex(Hold, "特殊"):
            self.attempt()
        with patch.object(self.task, "_ai_child", None), self.assertRaises(Hold):
            self.attempt()
        self.assertFalse(self.commands)

    def test_helper_and_control_agree_on_all_tap_limits(self) -> None:
        self.assertEqual(foot_walk.NUDGE_SECONDS, camera_agent.WALK_TAP_SINGLE)
        self.assertEqual(foot_walk.STEP_MIN, camera_agent.WALK_TAP_MIN)
        self.assertEqual(foot_walk.STEP_MAX, camera_agent.WALK_TAP_MAX)
        self.assertEqual(foot_walk.TURN_LIMIT_PX, camera_agent.WALK_MOVE_MAX)
