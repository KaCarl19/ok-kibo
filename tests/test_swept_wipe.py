"""清空今天看过的地方（src/kibo/swept.py 的 wipe）。假地形、假记录、临时目录，不碰主人的记录。"""
import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest.mock import patch

from src.kibo import swept
from src.kibo.swept import MAYBE, MISSED, NONE, Cells, Spots, Tracker
from tests.test_swept import DAY, land, px
from tests.test_swept_layer import RUN, SPOTS, ticks


class WipeTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.data = land()
        cells = Cells.build("xysg", self.data)
        spots = Spots.build(cells, [(sid, "某只", *px(self.data, e, n)) for sid, e, n in SPOTS])
        for name, value in (("cells_for", lambda region: cells), ("spots_for", lambda region: spots)):
            self.enterContext(patch.object(swept, name, value))
        self.addCleanup(swept.set_live, None)
        self.store, self.runs = self.folder / "swept", self.folder / "runs"

    def fly(self, name, path, start=0.):
        """一趟的记录写进 log.jsonl，返回这几行。"""
        rows = ticks(self.data, path, start)
        (self.runs / name).mkdir(parents=True, exist_ok=True)
        with open(self.runs / name / "log.jsonl", "a", encoding="utf-8") as log:
            log.writelines(json.dumps(row) + "\n" for row in rows)
        return rows

    def seen(self):
        book = swept.open_day(DAY, "xysg", self.store, self.runs)
        return {sid for sid, state in zip(book.spots.ids, book.seen.tolist()) if state >= MAYBE}

    def test_cleared_day_stays_empty_although_the_logs_are_still_there(self):
        self.fly(RUN, [(0, 0)] * 5)
        self.assertIn("a", self.seen())
        book = swept.wipe(DAY, "xysg", self.store, self.runs)
        self.assertFalse((book.state >= MAYBE).any() or (book.seen >= MAYBE).any())
        self.assertEqual(set(), self.seen())                     # 不会又从跑图记录里补回来

    def test_what_is_flown_afterwards_counts_again(self):
        self.fly(RUN, [(0, 0)] * 5)
        swept.wipe(DAY, "xysg", self.store, self.runs)
        self.fly("20261222_153000", [(-170, 170)] * 5)
        self.assertEqual({"c", "d"}, self.seen())
        self.fly(RUN, [(180, -180)] * 5, start=60.)              # 清空时还没跑完的那一趟，后面看到的算数
        self.assertTrue({"c", "d", "e"} <= self.seen())

    def test_a_run_cleared_halfway_counts_only_from_then_on(self):
        """清空以后那一趟接着飞，没正常收尾：从记录补算时，清空以前的那一截不能又补回来。"""
        self.fly(RUN, [(0, 0)] * 5)
        swept.wipe(DAY, "xysg", self.store, self.runs)
        self.fly(RUN, [(180, -180)] * 5, start=60.)
        found = self.seen()
        self.assertIn("e", found)
        self.assertNotIn("a", found)
        self.assertEqual(found, self.seen())

    def test_clearing_waits_for_a_read_that_already_started(self):
        """存档还在补算的时候点了清空：补算完存回去的那份，不能盖掉清空的。"""
        self.fly(RUN, [(0, 0)] * 5)
        halfway, go, real = Event(), Event(), swept.rebuild_run

        def slow(*args, **kwargs):
            halfway.set()
            go.wait(5.)
            return real(*args, **kwargs)
        with patch.object(swept, "rebuild_run", slow):
            reading = Thread(target=self.seen)
            reading.start()
            self.assertTrue(halfway.wait(5.))
            clearing = Thread(target=swept.wipe, args=(DAY, "xysg", self.store, self.runs))
            clearing.start()
            clearing.join(.3)
            go.set()
            reading.join(5.)
            clearing.join(5.)
        self.assertEqual(set(), self.seen())

    def test_cleared_day_stays_empty_when_the_ground_data_changes(self):
        """同一天里装了新的地形数据，存档要换算、再从记录补算：清掉的也不能回来。"""
        self.fly(RUN, [(0, 0)] * 5)
        swept.wipe(DAY, "xysg", self.store, self.runs)
        newer = Cells.build("xysg", replace(land(), version="2"))
        with patch.object(swept, "cells_for", lambda region: newer):
            self.assertEqual(set(), self.seen())
            self.fly("20261222_153000", [(-170, 170)] * 5)
            self.assertEqual({"c", "d"}, self.seen())

    def test_the_run_in_progress_starts_over_too(self):
        tracker = Tracker(RUN, root=self.store)
        swept.set_live(tracker)
        for row in self.fly(RUN, [(0, 0)] * 5):
            tracker.feed(row)
        book = tracker.books[DAY, "xysg"]
        before = book.changes
        swept.wipe(DAY, "xysg", self.store, self.runs)
        self.assertFalse((book.state >= MAYBE).any() or (book.seen >= MAYBE).any())
        self.assertGreater(book.changes, before)                 # 界面靠它知道要重画
        tracker.save()
        self.assertEqual(set(), self.seen())
        rows = self.fly(RUN, [(0, 0)] * 5, start=30.)
        for row in rows[:2]:                                     # 刚清空，要重新待够一秒半才算看到
            tracker.feed(row)
        self.assertFalse((book.seen >= MAYBE).any())
        for row in rows[2:]:
            tracker.feed(row)
        self.assertTrue((book.seen >= MAYBE).any())

    def test_ground_without_data_keeps_its_own_state(self):
        data = land(hole=lambda x, z: (abs(x) < 60) & (abs(z) < 60))
        cells = Cells.build("xysg", data)
        with patch.object(swept, "cells_for", lambda region: cells):
            book = swept.Book("xysg", DAY)
            empty = (book.state == NONE).copy()
            book.wipe()
            self.assertTrue(((book.state == NONE) == empty).all())
            self.assertTrue((book.state[~empty] == MISSED).all())

    def test_the_other_map_is_left_alone(self):
        self.fly(RUN, [(0, 0)] * 5)
        self.seen()
        swept.wipe(DAY, "fls", self.store, self.runs)
        self.assertIn("a", self.seen())


if __name__ == "__main__":
    unittest.main()
