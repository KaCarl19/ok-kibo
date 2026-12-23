import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from src.kibo.planner import plan_segments
from src.kibo.stuck_points import read_events
from tests.test_stuck_points import write_run


class RecordingPlannerTests(unittest.TestCase):
    def test_lost_location_once_and_never_across_transfer(self):
        with tempfile.TemporaryDirectory() as root:
            pos = dict(region="r", located=True, x=100, y=200, seg="1")
            write_run(root, "one", [pos, {"event": "定位丢失 5 秒"}, {"event": "超过 20 秒没有定位"},
                                    pos, {"event": "传送后暂未定位"}, {"event": "这里认不出位置"}])
            self.assertEqual(read_events(Path(root) / "one"), [("r", 100, 200, 3, "1", "定位丢失")])

    def test_side_scan_and_completely_blocked(self):
        point = SimpleNamespace(x=0, y=0, id="k")
        for radius, expected in [(40, set()), (120, {"k"})]:
            with self.subTest(radius=radius):
                segments, missed = plan_segments([point], [(100, 0)], "r", 1,
                                                  inside=lambda x, y: True, avoid=[(0, 0, radius)])
                self.assertEqual(missed, expected)
                self.assertEqual(bool(segments), not expected)

