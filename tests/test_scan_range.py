"""扫描范围只在一处设：存取、坏了怎么办、别处有没有跟着变。"""
import json
import math
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from src.kibo import scan_range


class Kept(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "configs" / "kibo_scan.json"
        for name, value in (("PATH", self.path), ("_mine", None), ("_read", False)):
            patcher = patch.object(scan_range, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def again(self):
        """像重开了软件。"""
        scan_range._mine, scan_range._read = None, False

    def test_follows_the_game_until_changed(self):
        self.assertEqual((None, 100.), (scan_range.chosen(), scan_range.metres()))
        with patch.object(scan_range, "GAME_M", 250):
            self.assertEqual(250., scan_range.metres(), "游戏的数改了，没动过的人跟着变")

    def test_a_change_is_kept(self):
        self.assertTrue(scan_range.choose(300))
        self.assertEqual(300., scan_range.metres())
        self.again()
        self.assertEqual((300, 300.), (scan_range.chosen(), scan_range.metres()))
        with patch.object(scan_range, "GAME_M", 250):
            self.assertEqual(300., scan_range.metres(), "他自己改过的听他的")
        self.assertTrue(scan_range.choose(None))
        self.again()
        self.assertEqual(100., scan_range.metres())

    def test_a_bad_file_counts_as_unchanged(self):
        self.path.parent.mkdir()
        for text in ("", "{", "[]", "null", '{"schema": 1}', '{"schema": 2, "metres": 300}', '{"schema": 1, "metres": 99}', '{"schema": 1, "metres": 1001}',
                     '{"schema": 1, "metres": "300"}', '{"schema": 1, "metres": true}', '{"schema": 1, "metres": NaN}', '{"schema": 1, "metres": 300.5}'):
            with self.subTest(text):
                self.path.write_text(text, encoding="utf-8")
                self.again()
                with self.assertLogs(scan_range.logger, "WARNING"):
                    self.assertEqual(100., scan_range.metres())
                self.assertEqual(text, self.path.read_text(encoding="utf-8"), "坏的留着，不动它")

    def test_only_sensible_numbers(self):
        for wrong in (99, 1001, 0, -5, 300.5, "300", True, math.nan):
            with self.subTest(wrong), self.assertRaises(ValueError):
                scan_range.choose(wrong)
        self.assertFalse(self.path.exists())
        for right in (100, 1000):
            self.assertTrue(scan_range.choose(right))

    def test_only_the_window_may_change_it(self):
        caught = []

        def other():
            try:
                scan_range.choose(300)
            except PermissionError as error:
                caught.append(error)
        thread = threading.Thread(target=other)
        thread.start()
        thread.join()
        self.assertEqual((1, 100.), (len(caught), scan_range.metres()))

    def test_unsaved_still_counts_now(self):
        with patch.object(scan_range, "replace_file", side_effect=PermissionError), self.assertLogs(scan_range.logger, "WARNING"):
            self.assertFalse(scan_range.choose(300))
        self.assertEqual(300., scan_range.metres())

    def test_pretending_leaves_no_trace(self):
        scan_range.choose(200)
        with self.assertRaises(KeyError), scan_range.pretend(500):
            self.assertEqual(500., scan_range.metres())
            raise KeyError
        self.assertEqual((200., 200), (scan_range.metres(), json.loads(self.path.read_text(encoding="utf-8"))["metres"]))


class Everywhere(unittest.TestCase):
    """改一个数，别处都跟着变。100 米的时候和以前一样，由各自原来的测试看着。"""

    def test_the_rule(self):
        from src.kibo import swept
        self.assertEqual(swept.Rule(ball=100.), swept.rule_now())
        with scan_range.pretend(300):
            self.assertEqual(swept.Rule(ball=300.), swept.rule_now())

    def test_the_run_ledger(self):
        from src.kibo.coverage import Coverage
        spot = NS(id="甲", x=0., y=0., z=0.)

        def seen(away, reach):
            with scan_range.pretend(reach):
                book = Coverage([spot], ground_at=lambda x, y: 0.)
            for t in (0., 1., 2.):                          # 账本建好以后再改，不影响这一趟
                book.observe_exact(t, (away, 0.), 1., 30., 0., None, lambda x, y: 0.)
            return len(book.scanned), len(book.near.scanned)
        self.assertEqual([(1, 1), (0, 1), (0, 0)], [seen(far, 100) for far in (80, 94, 97)])
        self.assertEqual([(1, 1), (1, 1), (0, 1), (0, 0)], [seen(far, 300) for far in (97, 285, 296, 305)])

    def test_caves_bosses_and_the_old_planner(self):
        from src.kibo import caves, teleport
        from src.kibo.planner import plan_segments
        self.assertEqual(90., caves.see_m())
        port = teleport.BOSS_PORTS["fls"][0]
        spot = port.land[0] + 200. / teleport.METERS_PER_PIXEL["fls"], port.land[1]
        self.assertEqual((None, ()), teleport.lookout("fls", [spot]))
        with scan_range.pretend(300):
            self.assertEqual(290., caves.see_m())
            self.assertEqual((0,), teleport.lookout("fls", [spot])[1])
        points = [NS(id=str(k), name="", x=float(x), y=0., category="可捕捉奇波") for k, x in enumerate((0, 200, 400))]
        stops = {}
        for reach in (100, 1000):
            with scan_range.pretend(reach):
                segments, _ = plan_segments(points, [(0., 10.)], "x", 1., inside=lambda x, y: True)
                stops[reach] = sum(len(segment.waypoints) for segment in segments)
        self.assertLess(stops[1000], stops[100])


if __name__ == "__main__":
    unittest.main()
