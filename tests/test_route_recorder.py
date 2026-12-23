import ast
import json
import math
import tempfile
import unittest
from contextlib import chdir
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.kibo.route import Route
from src.kibo.route_recorder import build_strokes, save_recording, simplify


def fix(x, y=0, **kwargs):
    return dict(dict(x=x, y=y, region="xysg", located=True), **kwargs)


class RouteRecorderTests(unittest.TestCase):
    def test_region_loading_jump_and_missing_fix(self):
        samples = [fix(0), fix(999, located=False), fix(900, region="fls"),
                   fix(75), fix(151), {"loading": True}, fix(152)]
        self.assertEqual(build_strokes(samples, 2),
                         [[(0, 0), (75, 0)], [(151, 0)], [(152, 0)]])

    def test_spacing_and_turns(self):
        points = [(0, 0), (9, 0), (70, 0), (70, 60), (70, 0)]
        result = simplify(points, 2)
        self.assertIn((70, 60), result)
        self.assertEqual(result[-1], (70, 0))
        self.assertTrue(all(math.dist(a, b)*2 <= 60 for a, b in zip(result, result[1:])))

    def test_saved_route_and_sidecar(self):
        with tempfile.TemporaryDirectory() as folder:
            samples = [fix(0), fix(30), fix(200)]
            path, count, meters = save_recording(folder, "山谷", "xysg", samples, 1)
            route = Route.load(path)
            self.assertEqual((route.source, route.region, count, meters), ("drawn", "xysg", 3, 30))
            self.assertEqual([len(s) for _, s in route.strokes()], [2, 1])
            self.assertEqual(json.loads(path.with_suffix(".track.json").read_text("utf8"))["samples"], samples)
            second, _, _ = save_recording(folder, "山谷", "xysg", samples, 1)
            self.assertNotEqual(second, path)

    def test_stationary_or_no_fix(self):
        with tempfile.TemporaryDirectory() as folder:
            for samples in ([], [fix(0), fix(0)]):
                self.assertIsNone(save_recording(folder, "短", "xysg", samples, 1))
            self.assertFalse(list(Path(folder).iterdir()))

    def test_task_has_no_input(self):
        source = Path(__file__).resolve().parents[1] / "src/tasks/RecordRouteTask.py"
        tree = ast.parse(source.read_text("utf-8-sig"))
        calls = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Attribute)}
        self.assertFalse(calls & {"send_key", "click", "swipe", "_tap"})

    def test_stop_saves_without_input(self):
        import numpy as np
        from src.tasks.RecordRouteTask import MapService, RecordRouteTask

        class Stopped(Exception):
            pass

        task = Mock(config={"地图": "自动识别", "保存名称": "回放"}, enabled=True)
        task.next_frame.return_value = np.full((90, 160, 3), 100, np.uint8)
        task.ocr.return_value = [SimpleNamespace(name="提升高度")]
        task._debug = None
        task.sleep.side_effect = [None, Stopped]
        service = Mock(_locator_region=None, _selected_region=None)
        service.state.side_effect = [SimpleNamespace(**fix(x), mounted=True, m_per_px=1) for x in (0, 30)]
        with tempfile.TemporaryDirectory() as folder, chdir(folder), patch.object(
                MapService, "ensure_running", return_value=service):
            with self.assertRaises(Stopped):
                RecordRouteTask.run(task)
            path = Path("user_data/recorded_routes/回放.json")
            self.assertEqual(len(Route.load(path).waypoints), 2)
            row = json.loads(path.with_suffix(".track.json").read_text("utf8"))["samples"][0]
            self.assertEqual({k: row["flags"][k] for k in ("mounted", "landed", "speed_digits")},
                             {"mounted": True, "landed": False, "speed_digits": None})
            self.assertIsInstance(row["flags"]["keys"], dict)
            self.assertTrue(row["flags"]["frame"].endswith(".jpg"))
        for method in ("send_key", "click", "swipe", "_tap"):
            getattr(task, method).assert_not_called()


class KeyLogTests(unittest.TestCase):
    def test_press_and_release_are_timed(self):
        from src.tasks.RecordRouteTask import KeyLog
        states = iter([{"Space": True}, {}, {"Space": True}, {"Ctrl": True}])
        times = iter([1.0, 1.1, 1.3, 2.0])
        log = KeyLog(0., keys=lambda: next(states), cursor=lambda: (5, 5), clock=lambda: next(times))
        held, cursor = set(), None
        for _ in range(4):
            held, cursor = log.poll(held, cursor)
        self.assertEqual(log.events, [(1.0, "Space", 1), (1.1, "Space", 0), (1.3, "Space", 1),
                                      (2.0, "Ctrl", 1), (2.0, "Space", 0)])
        self.assertEqual(log.mouse, [(1.0, 5, 5)])
