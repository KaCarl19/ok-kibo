import unittest
import struct
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from pathlib import Path

import cv2
import numpy as np

from src.kibo.route import Navigator, Route, Waypoint
from src.kibo.route_sim import SimWorld
from src.kibo.stuck_points import event_weight
from src.kibo.wall_sense import WallSense, thumbnail
from tools.collision_report import kind_of


class WallTests(unittest.TestCase):
    def setUp(self):
        self.image = np.random.default_rng(42).integers(30, 190, (90, 160), dtype=np.uint8)

    def test_quiet_center_with_moving_sides(self):
        sense = WallSense()
        for i in range(3):
            frame = self.image + i
            frame[:, :34] += 5*i
            frame[:, -34:] += 5*i
            self.assertEqual(sense.update(frame, i*.35, 0, 0, 1, 0), i == 2)
        sense.reset()
        self.assertFalse(sense.update(frame, 1.1, 0, 0, 1, 0))

    def test_approach_and_vetoes(self):
        expanded = self.image.copy()
        for x, dx in [(38, -4), (101, 4)]:
            expanded[23:41, x+dx:x+dx+21] = self.image[23:41, x:x+21]
        expanded[10:21] += 60
        for dt, heading, frame, allowed in [
                (.35, 4, expanded, True), (.35, 20, expanded, False),
                (4, 0, expanded, False), (.35, 0, self.image, False),
                (.35, 0, np.zeros_like(expanded), False)]:
            sense = WallSense()
            sense.update(self.image, 0, 0, 0, 1, 0)
            self.assertEqual(sense.update(frame, dt, 1, 0, 1, heading), allowed)
        color = cv2.cvtColor(self.image, cv2.COLOR_GRAY2BGR)
        self.assertEqual(thumbnail(color).shape, (90, 160))

    def test_prediction_reserves_first_recovery(self):
        world = SimWorld(obstacle=lambda w: True)
        world.mounted = True
        events = []
        logs = []
        nav = Navigator(world.state, lambda d: None, world.forward, self.fail, world.sleep,
                        lambda: world.time, logs.append, tick=.3, takeoff=0,
                        wall_sample=lambda s, straight, t: straight,
                        route_event=lambda kind, *pos: events.append(kind),
                        climb=world.sleep, reverse=world.sleep, mount=lambda: True)
        nav.walk(Route("测试", "模拟", [Waypoint(0, -30)]),
                 visit=lambda s: "L3" in events)
        self.assertEqual([e for e in events if not e.startswith("climb")],
                         ["L1","wall_ahead","L2"])
        self.assertEqual(nav.hints[0][2], 0)
        prediction = next(s for s in logs if kind_of(s) == "画面预判")
        self.assertEqual(event_weight(prediction)[1], 0)

    def test_obscured_mount_skips_first_climb(self):
        fire = np.full((180, 320, 3), (20, 55, 190), np.uint8)
        signal = WallSense().update(thumbnail(fire), 0, 0, 0, 1, 0)
        self.assertEqual(signal, "看不清")
        world = SimWorld(obstacle=lambda w: True)
        world.mounted = True
        events = []
        nav = Navigator(world.state, lambda d: None, world.forward, self.fail, world.sleep,
                        lambda: world.time, lambda m: None, takeoff=0, climb=world.sleep,
                        reverse=world.sleep, wall_sample=lambda *args: signal,
                        route_event=lambda kind, *pos: events.append(kind))
        nav.walk(Route("测试", "模拟", [Waypoint(0, -30)]), visit=lambda s: "L2" in events)
        self.assertEqual(events[0], "L1")

    def test_takeoff_and_recovery_grace_expire_on_frozen_position(self):
        world = SimWorld(obstacle=lambda w: True)
        world.mounted = True
        times = {}
        nav = Navigator(world.state, lambda d: None, world.forward, self.fail, world.sleep,
                        lambda: world.time, lambda m: None, tick=.25, takeoff=5,
                        climb=world.sleep, reverse=world.sleep,
                        route_event=lambda kind, *pos: times.setdefault(kind, world.time))
        nav.walk(Route("测试", "模拟", [Waypoint(0, -30)]), visit=lambda s: "L2" in times)
        self.assertGreaterEqual(times["L1"], 5 + 2 + 1.2)
        self.assertGreaterEqual(times["L2"] - times["L1"], 1.5 + 2 + 1.2)
        self.assertLess(times["L2"], 17)

    def test_denied_stationary_mount_retreats_once(self):
        from src.kibo.route import MOUNT_DENIED, Stuck
        world = SimWorld(obstacle=lambda w: True)
        mounts, reverse, events = [], [], []
        def mount():
            mounts.append(world.time)
            return MOUNT_DENIED
        def back(seconds):
            reverse.append(seconds)
            world.press("s", seconds)
        nav = Navigator(world.state, lambda d: None, world.forward, self.fail, world.sleep,
                        lambda: world.time, lambda m: None, tick=.25, takeoff=0,
                        climb=world.sleep, reverse=back, mount=mount,
                        route_event=lambda kind, *pos: events.append(kind))
        with self.assertRaises(Stuck):
            nav.walk(Route("测试", "模拟", [Waypoint(0, -30)]))
        self.assertEqual(events, ["L3", "narrow"])
        self.assertEqual(len(mounts), 1)
        self.assertEqual(sum(reverse), 8)
        self.assertLess(world.time, 20)

    def test_denied_in_moving_village_retries_normally(self):
        from src.kibo.route import MOUNT_DENIED
        world = SimWorld()
        calls = []
        nav = Navigator(world.state, lambda d: None, world.forward, self.fail, world.sleep,
                        lambda: world.time, lambda m: None, tick=.25, takeoff=0,
                        climb=world.sleep, reverse=lambda sec:world.press("s",sec),
                        mount=lambda: calls.append(world.time) or MOUNT_DENIED)
        nav.initial_denial = True
        from src.kibo.route import Stuck
        with self.assertRaises(Stuck):
            nav.walk(Route("测试", "模拟", [Waypoint(0, -55)]))
        self.assertEqual(len(calls),1)
        self.assertGreaterEqual(world.y,15)

    def test_retreat_uses_incoming_track_and_checks_distance(self):
        world = SimWorld()
        nav = Navigator(world.state, lambda d: world.move_mouse_relative(d*8),
                        world.forward, self.fail, world.sleep, lambda: world.time,
                        lambda m: None, reverse=self.fail)
        nav.trail = [(20, 0), (10, 0), (0, 0)]
        self.assertTrue(nav._retreat(Route("测试", "模拟"), world.state()))
        self.assertGreater(world.x, 14)
        self.assertGreaterEqual(np.hypot(world.x, world.y), 15)
        self.assertFalse(world.holding)

    def test_collision_report_requires_explicit_takeoff_interval(self):
        import json
        from tools.collision_report import collisions, markdown
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            events = [(0, "L1"), (1, "起飞爬升开始"), (4, "L1"), (6, "起飞爬升结束"),
                      (8, "L2"), (9, "L1")]
            (folder / "log.jsonl").write_text("\n".join(
                json.dumps(dict(t=t, event=event)) for t, event in events), encoding="utf8")
            rows = collisions(folder)
            self.assertEqual([r["kind"] for r in rows],
                             ["受阻爬升", "起飞误判", "起飞误判", "受阻爬升"])
            self.assertIn("实际受阻事件 2 次", "".join(markdown(folder, rows)))

    def test_archive_cadence_header_and_limit(self):
        from src.tasks.KiboRouteTask import _WallArchive
        with TemporaryDirectory() as temp:
            archive = _WallArchive(SimpleNamespace(folder=Path(temp), start=100))
            state = SimpleNamespace(x=1, y=2, m_per_px=.25, heading=None, mounted=True)
            archive.write(self.image, 101, state, True)
            blob = archive.path.read_bytes()
            header = struct.Struct("<d4fBBI")
            t, x, y, scale, heading, mounted, holding, size = header.unpack_from(blob)
            self.assertEqual((t, x, y, scale, mounted, holding), (1, 1, 2, .25, 1, 1))
            self.assertTrue(np.isnan(heading))
            self.assertEqual(size, len(blob)-header.size)
            data = np.frombuffer(blob, np.uint8, offset=header.size)
            self.assertEqual(cv2.imdecode(data, cv2.IMREAD_GRAYSCALE).shape, (90, 160))
            archive.write(self.image, 101.1, state, True)
            archive.limit = len(blob)*2-1
            archive.write(self.image, 102, state, True)
            self.assertEqual(archive.path.read_bytes(), blob)
