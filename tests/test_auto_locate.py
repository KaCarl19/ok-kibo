import types
import unittest

from src.kibo.map_service import MapService


class EnsureRunningTests(unittest.TestCase):
    def tearDown(self):
        MapService.ui_start = None
        MapService._instance = None

    def test_requests_ui_start_and_waits(self):
        MapService._instance = None
        calls = []

        def ui_start():
            calls.append(1)
            MapService.instance().worker = object()

        MapService.ui_start = ui_start
        self.assertIs(MapService.ensure_running(sleep=lambda s: None), MapService.instance())
        self.assertEqual(calls, [1])
        MapService.ensure_running(sleep=lambda s: None)
        self.assertEqual(calls, [1])  # 已经在跑就不再请求

    def test_without_ui_returns_none(self):
        MapService._instance = None
        self.assertIsNone(MapService.ensure_running(timeout=0, sleep=lambda s: None))


class EnsureLocatedTests(unittest.TestCase):
    def make(self, fixes):
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = KiboRouteTask.__new__(KiboRouteTask)
        log, keys = [], []
        task.log_info = lambda msg, **kw: log.append(msg)
        task.sleep = lambda s: None
        task._require_front = lambda: None
        task.send_key = lambda k, **kw: keys.append(k)
        task._close_map_ui = lambda: keys.append("close")
        task.config = {"前进键": "w"}
        task._tap = lambda k, seconds: keys.append(f"tap {k}")
        seq = iter(fixes)
        state = lambda: types.SimpleNamespace(located=next(seq, fixes[-1]))
        return task, state, log, keys

    def test_already_located(self):
        task, state, log, keys = self.make([True])
        self.assertIs(task._ensure_located(state), True)
        self.assertEqual((log, keys), ([], []))

    def test_opens_map_once_then_succeeds(self):
        task, state, log, keys = self.make([False] * 4 + [True, False])
        task._ensure_located(state, first_wait=0, retry_wait=0)
        self.assertEqual(keys, ["m", "close"])
        self.assertEqual(log[-1], "已定位")

    def test_gives_clear_error(self):
        task, state, log, keys = self.make([False])
        with self.assertRaises(ValueError):
            task._ensure_located(state, first_wait=0, retry_wait=0)
        self.assertEqual(keys, ["m", "close", "tap w", "tap w", "tap w"])

    def test_optional_returns_false_instead_of_error(self):
        task, state, log, keys = self.make([False])
        self.assertFalse(task._ensure_located(state, first_wait=0, retry_wait=0, required=False))
        self.assertEqual(log[-1], "小地图认不出当前位置，改为打开地图直接传送到起点")

    def test_another_map_is_open_goes_straight_to_the_teleport(self):
        """2026-12-22 实跑：人卡在新芽，要飞弗利斯。原来在原地挪三次、白等一分多钟才去传送。"""
        task, state, log, keys = self.make([False])
        task._map_region = lambda: "xysg"
        self.assertFalse(task._ensure_located(state, first_wait=0, retry_wait=0, required=False, going_to="fls"))
        self.assertEqual(keys, ["m", "close"])
        self.assertEqual(task._cross_target, "fls")
        self.assertIn("新芽山谷", log[-1])

    def test_right_map_but_unreadable_spot_teleports_without_wandering(self):
        for shown in ("fls", None):
            task, state, log, keys = self.make([False])
            task._map_region = lambda shown=shown: shown
            self.assertFalse(task._ensure_located(state, first_wait=0, retry_wait=0, required=False, going_to="fls"))
            self.assertEqual(keys, ["m", "close"])
            self.assertIsNone(vars(task).get("_cross_target"))
            self.assertEqual(log[-1], "小地图认不出当前位置，改为打开地图直接传送到起点")

    def test_last_known_region_from_recordings(self):
        import json, tempfile
        from pathlib import Path
        from src.tasks.KiboRouteTask import KiboRouteTask
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name, rows in (("zzz_backup", [{"located": True, "region": "fls"}]),
                               ("20261209_1", [{"located": True, "region": "xysg"}, {"event": "x"},
                                               {"located": False, "region": None}])):
                (root / name).mkdir()
                (root / name / "log.jsonl").write_text(
                    "\n".join(json.dumps(r) for r in rows), encoding="utf-8")
            import os
            os.utime(root / "zzz_backup" / "log.jsonl", (100, 100))
            self.assertEqual(KiboRouteTask._last_known_region(root), "xysg")
            self.assertIsNone(KiboRouteTask._last_known_region(root / "missing"))

    def test_moves_away_from_unreadable_spot(self):
        # 开关地图后还认不出：往前走一次后定位成功
        task, state, log, keys = self.make([False] * 5 + [True])
        task._ensure_located(state, first_wait=0, retry_wait=0)
        self.assertEqual(keys, ["m", "close", "tap w"])
        self.assertEqual(log[-1], "已定位")


if __name__ == "__main__":
    unittest.main()


class StuckEscapeTests(unittest.TestCase):
    def test_teleports_and_resumes_after_stuck(self):
        from src.kibo.route import Route, Stuck, Waypoint
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = KiboRouteTask.__new__(KiboRouteTask)
        log, teleports, walked, shown = [], [], [], []
        task.log_info = lambda msg, **kw: log.append(msg)
        task._hold_forward = lambda down: None
        task._mount = lambda: True
        task._state = lambda: types.SimpleNamespace(mounted=True)
        task._teleport_to_start = lambda route, state, force=False: teleports.append((len(route.waypoints), force)) or True
        route = Route("r", "fls", [Waypoint(i, i) for i in range(5)])

        class Nav:
            calls = 0

            def walk(self, route, laps, visit, progress, teleported):
                Nav.calls += 1
                walked.append(len(route.waypoints))
                progress(0, 0)
                if Nav.calls == 1:
                    raise Stuck(2)

        task._walk(Nav(), route, 1, None, lambda lap, i: shown.append(i), False)
        self.assertEqual(walked, [5, 4])
        self.assertEqual(teleports, [(4, True)])
        self.assertEqual(shown, [0, 1])  # 进度编号接着原路线

    def test_gives_up_segment_after_three_escapes(self):
        from src.kibo.route import Route, Stuck, Waypoint
        from src.tasks.KiboRouteTask import KiboRouteTask
        task = KiboRouteTask.__new__(KiboRouteTask)
        log = []
        task.log_info = lambda msg, **kw: log.append(msg)
        task._hold_forward = lambda down: None
        task._mount = lambda: True
        task._state = lambda: types.SimpleNamespace(mounted=True)
        task._teleport_to_start = lambda route, state, force=False: True
        route = Route("r", "fls", [Waypoint(i, i) for i in range(20)])

        class Nav:
            def walk(self, route, laps, visit, progress, teleported):
                raise Stuck(1)

        task._walk(Nav(), route, 1, None, lambda lap, i: None, False)
        self.assertIn("被地形困住：传送脱困，从第 20 个点接着跑", log)


class StaleFixTests(unittest.TestCase):
    def test_same_source_frame_keeps_stamp_between_queries(self):
        import time
        from src.kibo import map_service as ms
        service = ms.MapService(marks=types.SimpleNamespace(version=0, ensure_day=lambda: None))
        fix = types.SimpleNamespace(region="fls", x=1, y=2, score=.9)
        captured = time.time() - .1
        for _ in range(2):
            service._apply("frame", (service.generation, fix, "已定位", 0, 8, 90., captured, False))
            self.assertEqual(service.state().fix_at, captured)
        service._apply("frame", (service.generation, None, "定位中", 0, 8, None))
        self.assertIsNone(service.state().fix_at)

    def test_old_fix_is_not_located(self):
        import time
        from src.kibo import map_service as ms
        service = ms.MapService(marks=types.SimpleNamespace(version=0, ensure_day=lambda: None))
        fix = types.SimpleNamespace(region="fls", x=1, y=2, score=.9)
        service._apply("frame", (0, fix, "已定位", 0, 8, 90.0))
        self.assertTrue(service.state().located)
        service.fix_at = time.time() - ms.FIX_STALE_SECONDS - 1  # 画面卡住，定位没再更新
        self.assertFalse(service.state().located)
