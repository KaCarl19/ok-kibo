"""相邻星标不能在发现记录簿二次合并。所用位置、时间和画面均为虚构。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from src.kibo.records import RecordBook, meters_per_px


class MapBookIdentityTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "test.jsonl"
        self.book = RecordBook(self.path)
        self.now = 1800000000

    def test_neighbours_survive_reload_and_reverse_order(self):
        for gap in [12, 15, 19]:
            for region in ("fls", "xysg"):
                with self.subTest(gap=gap, region=region):
                    book = RecordBook(self.path.with_name(f"{region}{gap}.jsonl"))
                    x = 500 + gap / meters_per_px(region)
                    for key, pos in [("A", 500), ("B", x)]:
                        self.assertIsNotNone(book.add(region, pos, 500, None, "map_minimap",
                                                      mark_id=key, now=self.now))
                    for key, pos in [("B", x), ("A", 500)]:
                        r = RecordBook(book.path).add(region, pos, 500, "段一", "apmap_notice",
                                                      now=self.now+5, mark_id=key, screenshot=key+".jpg")
                        self.assertEqual(r.mark_id, key)
                        self.assertIsNone(book.add(region, pos, 500, "段二", "apmap_notice",
                                                   now=self.now+10, mark_id=key))
                    self.assertEqual([(r.mark_id, r.screenshot) for r in book.all()],
                                     [("A", "A.jpg"), ("B", "B.jpg")])

    def test_motion_with_same_id_does_not_duplicate(self):
        for step in (0, 25, 50, 75, 50):
            self.book.add("fls", 500+step/meters_per_px("fls"), 100, None, "map_minimap",
                          now=self.now+step, mark_id="same")
        self.assertEqual(len(self.book.all()), 1)

    def test_identity_scoped_to_map_and_game_day(self):
        for region, dt in [("fls", 0), ("xysg", 0), ("fls", 86400)]:
            self.book.add(region, 500, 500, None, "map_minimap", now=self.now+dt, mark_id="A")
        self.assertEqual(len(self.book.all()), 3)

    def test_legacy_row_upgrades_once_without_losing_original(self):
        old = self.book.add("fls", 500, 500, None, "map_minimap", now=self.now, screenshot="old.jpg")
        self.assertNotIn("mark_id", json.loads(self.path.read_text(encoding="utf8")))
        self.book.add("fls", 505, 500, "段一", "apmap_notice", now=self.now+1, mark_id="A")
        self.book.add("fls", 506, 500, "段一", "apmap_notice", now=self.now+1, mark_id="B")
        first, second = self.book.all()
        self.assertEqual((first.mark_id, first.time_bj, first.screenshot), ("A", old.time_bj, "old.jpg"))
        self.assertEqual(second.mark_id, "B")

    def test_legacy_neighbour_does_not_steal_matching_id(self):
        self.book.add("xysg", 50, 500, None, "map_minimap", now=self.now)
        self.book.add("xysg", 500, 500, None, "map_minimap", now=self.now, mark_id="A")
        self.book.add("xysg", 51, 500, "段一", "apmap_notice", now=self.now+30, mark_id="A")
        a, b = self.book.all()
        self.assertIsNone(a.route)
        self.assertEqual(b.route, "段一")

    def test_map_and_route_write_independent_neighbours_once(self):
        import numpy as np
        from src.ui.MapTab import MapTab
        from src.kibo.apmap_client import MapState
        from src.tasks.KiboRouteTask import KiboRouteTask
        ui = SimpleNamespace(book=self.book)
        state = MapState("fls", 500, 500, 0, 1, True, meters_per_px("fls"), None, 100)
        marks = [dict(region="fls", id=key, x=500+dist/state.m_per_px, y=500, last=99,
                      precise_hits=3, edge=False) for key, dist in (("A", 0), ("B", 19))]
        for mark in marks:
            MapTab._on_event(ui, "special_kibo_record", mark)
        self.assertEqual(len(self.book.all()), 2)
        task = Mock(frame=np.zeros((20, 20, 3), dtype=np.uint8), config={})
        task.book = RecordBook(self.path)
        with patch("src.kibo.kibo_marks.KiboMarks.shared") as shared:
            shared.return_value.clock.return_value = 100
            shared.return_value.marks.return_value = list(reversed(marks))
            for _ in range(2):
                KiboRouteTask._check_kibo(task, state, SimpleNamespace(name="段一"))
        self.assertEqual(task.log_info.call_count, 2)
        records = self.book.all()
        self.assertEqual(len(records), 2)
        self.assertTrue(all(r.route == "段一" and r.screenshot for r in records))
        self.assertEqual(len({r.screenshot for r in records}), 2)


    def test_route_alone_keeps_two_ids(self):
        import numpy as np
        from src.kibo.apmap_client import MapState
        from src.tasks.KiboRouteTask import KiboRouteTask
        state = MapState("xysg", 500, 500, 0, 1, True, meters_per_px("xysg"), None, 100)
        marks = [dict(region=state.region, id=key, x=500+dist/state.m_per_px, y=500,
                      last=99, precise_hits=3, edge=False) for key, dist in (("A", 0), ("B", 12))]
        task = Mock(frame=np.zeros((20, 20, 3), dtype=np.uint8), config={})
        task.book = self.book
        with patch("src.kibo.kibo_marks.KiboMarks.shared") as shared:
            shared.return_value.clock.return_value = 100
            shared.return_value.marks.return_value = marks
            for _ in range(2):
                KiboRouteTask._check_kibo(task, state, SimpleNamespace(name="段一"))
        self.assertEqual([r.mark_id for r in RecordBook(self.path).all()], ["A", "B"])
        self.assertEqual(task.log_info.call_count, 2)
