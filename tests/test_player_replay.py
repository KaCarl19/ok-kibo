import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.kibo import player_replay
from src.kibo.route import Route, Waypoint
from src.kibo.route_recorder import save_recording


def _samples():
    # 两笔：中间一次加载画面（传送）切开
    out = [dict(t=i * .5, x=1000. + i * 20, y=2000., region="fls", located=True, flags={}) for i in range(12)]
    out.append(dict(t=6.2, x=None, y=None, loading=True))
    out += [dict(t=7 + i * .5, x=3000., y=1000. + i * 20, region="fls", located=True, flags={}) for i in range(12)]
    return out


class PlayerReplayTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        path, _, _ = save_recording(self.folder, "我的录制", "fls", _samples(), .3)
        self.recording = path
        keys = {"events": [[1.0, "W", 1], [2.0, "Space", 1], [3.2, "Space", 0],
                           [8.0, "Ctrl", 1], [8.6, "Ctrl", 0], [12.0, "W", 0]], "frames": None}
        (self.folder / "我的录制.keys.json").write_text(json.dumps(keys), encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_segments_with_player_keys(self):
        logs = []
        region, paths = player_replay.build(self.recording, log=logs.append)
        self.assertEqual(region, "fls")
        self.assertEqual([p.name for p in paths], ["01.json", "02.json"])
        first, second = (Route.load(p) for p in paths)
        self.assertTrue(first.replay and second.replay)
        self.assertEqual([a["key"] for a in first.actions], ["up"])
        self.assertAlmostEqual(first.actions[0]["dur"], 1.2)
        self.assertEqual([a["key"] for a in second.actions], ["down"])
        self.assertIsNone(first.horizon)  # 没有画面：用地图默认低头角度
        self.assertTrue(any("2 段回放路线" in line for line in logs))

    def test_a_file_held_for_a_moment_by_another_program_is_waited_for(self):
        """2026-12-22 实机：刚写好的几个文件正被杀毒软件扫着，文件夹改不了名，报「Access is denied」就不飞了。等一下就好。"""
        real, busy = Path.rename, [3]

        def rename(path, target):
            if busy[0]:
                busy[0] -= 1
                raise PermissionError(13, "Access is denied")
            return real(path, target)
        with patch.object(Path, "rename", rename), patch.object(player_replay.time, "sleep") as slept:
            _, paths = player_replay.build(self.recording, log=lambda _: None)
            self.assertTrue(all(p.is_file() for p in paths))
            self.assertEqual(3, slept.call_count)
            busy[0] = 99
            (self.folder / "我的录制.keys.json").write_text(json.dumps({"events": []}), encoding="utf-8")
            with self.assertRaises(ValueError) as said:
                player_replay.build(self.recording, log=lambda _: None)
        self.assertIn("别的程序", str(said.exception))
        self.assertNotIn("denied", str(said.exception))

    def test_cache_reused_until_recording_changes(self):
        _, paths = player_replay.build(self.recording, log=lambda _: None)
        stamp = paths[0].stat().st_mtime_ns
        logs = []
        _, again = player_replay.build(self.recording, log=logs.append)
        self.assertEqual(again, paths)
        self.assertEqual(paths[0].stat().st_mtime_ns, stamp)
        self.assertEqual(logs, [])
        keys = self.folder / "我的录制.keys.json"
        keys.write_text(json.dumps({"events": []}), encoding="utf-8")
        _, rebuilt = player_replay.build(self.recording, log=logs.append)
        self.assertEqual(Route.load(rebuilt[0]).actions, [])
        self.assertTrue(Route.load(rebuilt[0]).replay)  # 没按升降也照回放走

    def test_track_file_selected_maps_to_recording(self):
        region, paths = player_replay.build(self.folder / "我的录制.track.json", log=lambda _: None)
        self.assertEqual((region, len(paths)), ("fls", 2))

    def test_missing_track_is_explained(self):
        (self.folder / "我的录制.track.json").unlink()
        with self.assertRaisesRegex(ValueError, "配套轨迹"):
            player_replay.build(self.recording, log=lambda _: None)

    def test_route_round_trip_keeps_replay_fields(self):
        path = self.folder / "r.json"
        Route("r", "fls", [Waypoint(1, 2), Waypoint(3, 4)], replay=True, horizon=.31).save(path)
        route = Route.load(path)
        self.assertTrue(route.replay)
        self.assertAlmostEqual(route.horizon, .31)
        Route("p", "fls", [Waypoint(1, 2)]).save(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertNotIn("replay", data)
        self.assertNotIn("horizon", data)

    def test_route_task_uses_replay_plan(self):
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = KiboRouteTask.__new__(KiboRouteTask)
        task._replay_plan = ("fls", [Path("a.json"), Path("b.json")])
        self.assertEqual(task._full_regions("xysg"), ["fls"])
        self.assertEqual(task._full_segments("fls"), [Path("a.json"), Path("b.json")])
        self.assertEqual(task._full_segments("xysg"), [])

    def test_navigation_replays_without_actions(self):
        from unittest.mock import Mock
        from src.kibo.route import FlightHeight, Navigator
        from src.kibo.route_sim import SimWorld
        world = SimWorld()
        world.mounted = True
        nav = Navigator(world.state, Mock(), world.forward, lambda *a: None, world.sleep, lambda: world.time,
                        Mock(), flight=FlightHeight(target=50), climb=world.sleep, descend=world.sleep, tick=.25)
        nav.walk(Route("t", "模拟", [Waypoint(0, 0), Waypoint(0, -60)], replay=True))
        self.assertTrue(nav.owner_replay)
        self.assertEqual(nav.owner_actions, [])

if __name__ == "__main__":
    unittest.main()
