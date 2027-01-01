"""长趟录像只在临时目录模拟，不读本机记录。"""
import json
import tempfile
import unittest
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from src.kibo.battle.play import Diary
from src.kibo import run_pictures as pictures
from src.kibo.run_recorder import RunRecorder


class PictureTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.free, self.now = 10 << 30, 0.
        self.image = np.zeros((36, 64, 3), np.uint8)
        self.enterContext(patch.object(pictures, "_warned", set()))
        self.enterContext(patch("shutil.disk_usage", lambda _: SimpleNamespace(free=self.free)))
        self.enterContext(patch("src.kibo.scan_range.metres", return_value=100))

    def recorder(self):
        rec = RunRecorder(self.root, clock=lambda: self.now)
        self.addCleanup(rec.close)
        return rec

    def test_low_space_pauses_pictures_not_rows(self):
        self.free = 2 << 30
        rec = self.recorder()
        rec.tick(None, self.image)
        rec.still("测试", self.image)
        rec.save_probe_frame(self.image, 1)
        rec.save_probe_burst(1)
        rec.event("继续")
        rec.close()
        self.assertEqual([], list(rec.folder.rglob("*.jpg")))
        rows = [json.loads(line) for line in (rec.folder / "log.jsonl").read_bytes().splitlines()]
        self.assertIsNone(rows[0]["frame"])
        self.assertEqual("继续", rows[-1]["event"])
        self.assertFalse(any("still" in row or "probe_frame" in row or "probe_burst" in row for row in rows))

    def test_battle_diary_obeys_the_same_floor(self):
        self.free = 2 << 30
        diary = Diary(self.root)
        self.addCleanup(diary.close)
        diary.picture(self.image, 1.)
        diary.clip(self.image, (60, 60, 600, 240), "诊断")
        diary.row(t=1.)
        diary.close()
        self.assertEqual(["log.jsonl"], [p.name for p in diary.folder.iterdir()])
        self.assertEqual({"t": 1.}, json.loads((diary.folder / "log.jsonl").read_bytes()))

    def test_warn_once_and_resume_after_space_is_freed(self):
        with patch.object(pictures, "_warn") as warn:
            self.free = 500_000_000
            rec = self.recorder()
            rec._storage.maintain()
            rec._storage.maintain()
            another = pictures.share(self.root)
            another.release()
            warn.assert_called_once_with()
            self.free = 4 << 30
            rec._storage.maintain()
            rec.tick(None, self.image)
            self.assertEqual(1, rec.count)
            self.free = 1
            rec._storage.maintain()
            self.assertEqual(2, warn.call_count)

    def test_same_run_shares_space_and_stops_after_the_last_writer(self):
        rec = self.recorder()
        from src.tasks.hunt_hands import Record
        book = Record(rec.folder)
        self.addCleanup(book.close)
        store = rec._storage
        self.assertIs(store, book._storage)
        with patch.object(pictures, "MAX_BYTES", 1000):
            rec.tick(None, self.image)
            self.assertEqual(1, rec.count)
            book.picture(self.image, 3.)
            book.row(t=3., marked=True)
            book.close()
            self.assertEqual(1, len(list(rec.folder.rglob("*.jpg"))))
            self.assertTrue(store.thread.is_alive())
            rec.close()
            self.assertFalse(store.thread.is_alive())
            self.assertNotIn(rec.folder.absolute(), pictures._open)

    def fill(self, count=40):
        self.enterContext(patch.object(pictures, "monotonic", lambda: self.now))
        self.enterContext(patch.object(pictures, "CHECK_S", 200.))       # 攒满后手动查一次
        self.enterContext(patch.object(pictures, "MAX_BYTES", count * 10))
        rec = self.recorder()
        paths = []
        for k in range(count):
            self.now = k * 10.
            path = rec.folder / "frames" / f"{k:06d}.jpg"
            paths.append(path)
            self.assertTrue(rec._storage.write(path, bytes(10)))
            if k == 6:
                rec.flight(marked=True)
            elif k == 8:
                rec.event("需要看看")
        return rec, paths

    def test_thin_ordinary_images_first_and_keep_recent_event_and_marked(self):
        rec, paths = self.fill()
        store = rec._storage
        self.assertFalse(store.write(rec.folder / "未存.jpg", b"x"))
        store.maintain()
        self.assertEqual(300, store.used)
        self.assertTrue(all(p.exists() for p in paths[:3] + paths[-13:] + [paths[6], paths[8]]))
        self.assertFalse(paths[4].exists())
        self.assertTrue(store.write(paths[-1], b"ab"))
        self.assertEqual(292, store.used)

    def test_keep_file_and_replaced_images_are_untouched(self):
        rec, paths = self.fill()
        keep = rec.folder / "keep.txt"
        keep.touch()
        rec._storage.maintain()
        self.assertTrue(all(p.exists() for p in paths))
        keep.unlink()
        paths[4].write_bytes(b"new")
        rec._storage.maintain()
        self.assertEqual(b"new", paths[4].read_bytes())

    def test_even_after_a_pause_the_very_last_pictures_stay(self):
        rec, paths = self.fill(41)
        self.now += 3600.
        store = rec._storage
        # 只剩收尾的几张没标记，不能为了腾地方把它们清掉。
        for picture in list(store.saved.values())[:-3]:
            picture.marked = True
        store.maintain()
        self.assertTrue(all(p.exists() for p in paths[-3:]))

    def test_a_slow_delete_does_not_hold_up_recording(self):
        rec, paths = self.fill()
        start, resume = Event(), Event()
        original = Path.unlink

        def slow(path):
            start.set()
            resume.wait(4)
            original(path)

        with patch.object(Path, "unlink", slow):
            worker = Thread(target=rec._storage.maintain)
            worker.start()
            try:
                self.assertTrue(start.wait(2))
                self.assertTrue(rec.tick(None, self.image))
                self.assertFalse(rec._storage.write(paths[4], b"x"))
                self.assertTrue(worker.is_alive())
            finally:
                resume.set()
                worker.join(3)

    def test_unavailable_disk_is_rechecked_and_never_counts_as_infinite_room(self):
        rec = self.recorder()
        with patch("shutil.disk_usage", side_effect=OSError):
            rec._storage.maintain()
        self.assertFalse(rec._storage.ready())
        rec._storage.maintain()
        self.assertTrue(rec._storage.ready())

    def test_partial_write_still_uses_up_space(self):
        rec = self.recorder()
        put = Path.write_bytes

        def partial(path, data):
            put(path, data[:8])
            raise OSError("写到一半盘满了")

        with patch.object(Path, "write_bytes", partial), self.assertRaises(OSError):
            rec._storage.write(rec.folder / "未写完.jpg", bytes(10))
        self.assertGreaterEqual(rec._storage.used, 8)

    def test_space_measurement_expires_while_the_check_is_stuck(self):
        with patch.object(pictures, "monotonic", lambda: self.now):
            rec = self.recorder()
            self.now += pictures.CHECK_S * 3 + 1
            self.assertFalse(rec._storage.ready())
            rec._storage.maintain()
            self.assertTrue(rec._storage.ready())

    def test_no_other_folder_can_enter_the_cleanup_list(self):
        rec = self.recorder()
        for path in (self.root / "外面.jpg", rec.folder / ".." / "旁边.jpg", rec.folder / "别的" / "其他.jpg"):
            self.assertFalse(rec._storage.write(path, b"x"))
        self.assertEqual({}, rec._storage.saved)

    def test_no_leaked_monitor_when_a_battle_writer_cannot_start(self):
        with patch("src.kibo.battle.play.Thread") as worker:
            worker.return_value.start.side_effect = RuntimeError("线程开不起来")
            with self.assertLogs("src.kibo.battle.play", "WARNING"):
                diary = Diary(self.root)
        self.assertIsNone(diary.thread)
        self.assertTrue(diary.file.closed)
        self.assertNotIn(Path(diary.file.name).parent, pictures._open)
        diary.picture(self.image, 0.)
        diary.close()
