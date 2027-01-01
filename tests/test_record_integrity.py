"""仅使用临时目录、模拟画面和合成故障。"""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from src.kibo import run_recorder as video
from src.kibo.records import RecordBook


class RecordIntegrityTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.path = Path(root) / "book.jsonl"
        self.book = RecordBook(self.path)

    def add(self, name="A", **kwargs):
        return self.book.add("fls", 5, 10, None, "test", mark_id=name, now=1800000000, **kwargs)

    def test_partial_tail_bad_bytes_and_invalid_rows_do_not_hide_complete_records(self):
        self.add()
        self.add("B")
        first, last = self.path.read_bytes().splitlines()
        invalid = json.loads(first)
        invalid["x"] = float("nan")
        original = b"\n".join((first, b"[]", b"\xff", b"{}", json.dumps(invalid).encode(), last, b'{"x":'))
        self.path.write_bytes(original)
        with self.assertLogs("src.kibo.records", level="WARNING") as messages:
            for _ in range(2):
                self.assertEqual([r.mark_id for r in self.book.all()], ["A", "B"])
        self.assertEqual(len(messages.output), 1)
        self.assertIn("5 行损坏", messages.output[0])
        self.assertIsNotNone(self.add("C"), "坏了几行不耽误记新的，不然以后每发现一只都记不上，跑图也跟着断")
        self.assertEqual(original.split(b"\n"), self.path.read_bytes().split(b"\n")[:-2], "坏的那几行原样留着")
        self.assertEqual([r.mark_id for r in self.book.all()], ["A", "B", "C"])

    def test_said_to_be_wrong_is_written_down_and_taken_back(self):
        """看错了的在自己那一行写明，别的天、别的行、不认识的项一个字节都不动；找回来的去掉。没有要改的不碰文件。"""
        self.add()
        self.add("B")
        self.book.add("fls", 5, 10, None, "test", mark_id="A", now=1800000000 + 2 * 86400)
        rows = [dict(json.loads(line), later=1) for line in self.path.read_bytes().splitlines()]
        self.path.write_bytes(b"\n".join(json.dumps(row, ensure_ascii=False).encode() for row in rows))
        before, day = self.path.read_bytes(), self.book.all()[0].time_bj[:10]
        self.assertEqual(1, self.book.mark_wrong(day, {"A", "没有这一只"}))
        first, *others = self.path.read_bytes().split(b"\n")
        self.assertEqual({**rows[0], "wrong": True}, json.loads(first))
        self.assertEqual(before.split(b"\n")[1:], others)
        self.assertEqual([True, False, False], [one.wrong for one in self.book.all()])
        self.book.add("fls", 5, 10, "第一段", "test", mark_id="A", now=1800000000)       # 又补了路线名，还是看错了的
        self.assertEqual([True, False, False], [one.wrong for one in self.book.all()])
        with patch.object(self.book, "_replace") as written:
            self.assertEqual(0, self.book.mark_wrong(day, {"A"}))
            written.assert_not_called()
        self.assertEqual(1, self.book.mark_wrong(day, set()))
        self.assertEqual([False] * 3, [one.wrong for one in self.book.all()])
        self.assertNotIn(b"wrong", self.path.read_bytes())

    def test_what_became_of_it_is_written_down_and_taken_back(self):
        """抓到了、去了没有的写在自己那一行，别的都不动；改回还在的去掉。只数和看没看错不受影响，没有这一项的旧记录照样读。"""
        self.add()
        self.add("B")
        before, day = self.path.read_bytes(), self.book.all()[0].time_bj[:10]
        self.assertEqual([None, None], [one.over for one in self.book.all()])
        self.assertEqual(1, self.book.mark_over(day, {"A": "away", "没有这一只": "caught"}))
        first, *others = self.path.read_bytes().split(b"\n")
        self.assertEqual({**json.loads(before.split(b"\n")[0]), "over": "away"}, json.loads(first))
        self.assertEqual(before.split(b"\n")[1:], others)
        self.assertEqual(1, self.book.mark_over(day, {"A": "caught"}))
        self.assertEqual([("caught", False), (None, False)], [(one.over, one.wrong) for one in self.book.all()])
        with patch.object(self.book, "_replace") as written:
            self.assertEqual(0, self.book.mark_over(day, {"A": "caught"}))
            self.assertEqual(0, self.book.mark_over("2001-01-01", {}), "别的天的不动")
            written.assert_not_called()
        self.assertEqual(1, self.book.mark_over(day, {}))
        self.assertEqual(before, self.path.read_bytes())

    def test_upgrade_and_append_preserve_unknown_fields_and_unterminated_final_row(self):
        self.add()
        row = json.loads(self.path.read_bytes())
        row["future"] = {"version": 8}
        self.path.write_bytes(json.dumps(row).encode())
        self.add("B")
        self.book.add("fls", 5, 10, "第一段", "test", mark_id="A", now=1800000001)
        first, last = map(json.loads, self.path.read_bytes().splitlines())
        self.assertEqual(first["future"], row["future"])
        self.assertEqual(first["route"], "第一段")
        self.assertEqual(last["mark_id"], "B")

    def test_failed_sync_or_replace_preserves_bytes_and_does_not_suppress_retry(self):
        self.add()
        for i, failure in enumerate(["fsync", "replace"]):
            with self.subTest(failure), patch("src.kibo.records.os." + failure,
                                              side_effect=PermissionError("模拟占用")):
                before = self.path.read_bytes()
                args = ("unknown", i * 1000, 1, "第一段", "test")
                with self.assertRaises(OSError):
                    self.book.add(*args, now=1800000000)
                self.assertEqual(self.path.read_bytes(), before)
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])
            self.assertIsNotNone(self.book.add(*args, now=1800000001))

    def test_external_change_during_capture_is_not_overwritten(self):
        self.add()
        before = self.path.read_bytes()

        def capture():
            self.path.write_bytes(before + b"\n")
            return "test.jpg"

        with self.assertRaisesRegex(OSError, "保存期间"):
            self.add("B", screenshot_factory=capture)
        self.assertEqual(self.path.read_bytes(), before + b"\n")

    def test_multiple_books_commit_distinct_marks_once(self):
        capture = Mock(return_value="synthetic.jpg")

        def submit(i):
            return RecordBook(self.path).add("fls", 5, 10, "第一段", "test", now=1800000000,
                                             mark_id=str(i % 12), screenshot_factory=capture)

        with ThreadPoolExecutor(max_workers=8) as pool:
            saved = tuple(pool.map(submit, range(60)))
        self.assertEqual(sum(record is not None for record in saved), 12)
        self.assertEqual(len(self.book.all()), 12)
        self.assertEqual(capture.call_count, 12)

    def test_invalid_numbers_rejected_before_writing(self):
        for value in (True, float("inf"), float("nan"), -1):
            with self.subTest(value), self.assertRaises(ValueError):
                self.add(accuracy_m=value)
        self.assertFalse(self.path.exists())


class SecondLookTests(TestCase):
    """长期记录擦不掉：近处看准过两眼才写。提醒、地图上的星照旧看到一眼就有。"""
    SEEN = ("xysg", 1024., 1024., False, .96, "小地图图标推算", 8., None)

    def setUp(self):
        from src.kibo.kibo_marks import KiboMarks
        from src.kibo.map_service import MapService
        self.now = 1800000000.
        self.store = KiboMarks(Path(self.enterContext(TemporaryDirectory())) / "marks.json", lambda: self.now)
        self.service, self.told = MapService(self.store, clock=lambda: self.now), []
        self.service.listeners.append(lambda event, payload: self.told.append(event) or True)

    def look(self, alerted=False):
        self.now += .25
        self.service._kibo_batch(self.service.generation, self.now - 1800000000, (), (self.SEEN,), alerted)

    def test_told_at_once_but_written_down_on_the_second_look(self):
        self.look(alerted=True)
        self.assertEqual(1, len(self.store.marks()))
        self.assertIn("special_kibo", self.told)
        self.assertNotIn("special_kibo_record", self.told)
        self.look()
        self.look()
        self.assertEqual(1, self.told.count("special_kibo_record"))

    def test_on_a_spawn_point_one_look_is_enough(self):
        """正好对上刷新点的，不是那种晃到一眼的假的。不写的话，过了凌晨 4 点这一只就没了，统计还当成扫过没出。"""
        self.store.snapper = lambda region, spots: {"id": 7}
        self.look()
        self.assertIn("special_kibo_record", self.told)

    def test_the_words_do_not_promise_a_star_that_is_not_there(self):
        """第一眼先算到了旁边那颗星头上：图上没有多一颗，不能说已经标上了。"""
        from apmap.bsm.render import METERS_PER_PIXEL
        self.store.snapper = lambda region, spots: {"id": 7} if spots[0][0] < 1030 else {"why": "太远"}
        for _ in range(2):
            self.look()
        self.now += 60
        self.SEEN = ("xysg", 1024. + 45 / METERS_PER_PIXEL["xysg"], 1024., *self.SEEN[3:])
        said = []
        for _ in range(2):
            self.look()
            said.append((len(self.store.marks()), self.service.mark_notice("xysg")))
        self.assertEqual([1, 2], [count for count, _ in said])
        self.assertIn("旁边标过一只", said[0][1])
        self.assertNotIn("已经标在地图上", said[0][1])
        self.assertNotIn("旁边", said[1][1], "这时候图上多出来一颗，是它自己了")

    def test_one_he_brought_back_himself_needs_no_second_look(self):
        self.look()
        mark, = self.store.data["marks"]
        mark["restored"], mark["precise_hits"] = True, 0
        self.look()
        self.assertIn("special_kibo_record", self.told)

    def test_seen_before_the_account_was_known(self):
        """还没认准是哪个游戏号时看到的，认准了补记：只看准过一眼的只留标记，不写长期记录。"""
        for looks, written in ((1, 0), (2, 1)):
            self.store.hold()
            for _ in range(looks):
                self.look()
            self.assertEqual(written, len(self.store.release()))
            self.store.delete(self.store.marks()[0]["id"])
            self.store.data["deleted"].clear()

    def test_in_a_place_with_walls_the_metres_count(self):
        """空气墙里飞不近，靠画面上的米数，也要两眼。"""
        from src.kibo.kibo_marks import is_sure
        self.assertEqual([False, True], [is_sure({"precise_hits": 0, "measured": n}) for n in (1, 2)])


class PointRecordTests(TestCase):
    """长期记录对到刷新点：坐标照旧，多记一项 snap；旧记录可以补上，一个字段也不丢。"""
    T = 1800000000

    def setUp(self):
        from src.kibo import snap
        from tests.test_snap import spawn, table
        rows = table(spawn(7, 0), spawn(8, 8), spawn(9, 60))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "book.jsonl"
        self.plain = RecordBook(self.path)
        self.book = RecordBook(self.path, snapper=lambda region, spots: snap.fix(region, spots, rows))

    def add(self, book, east, after=0, **kwargs):
        from tests.test_snap import seen
        return book.add("xysg", *seen(east), None, "test", now=self.T + after, accuracy_m=8, **kwargs)

    def rows(self):
        return [json.loads(line) for line in self.path.read_bytes().splitlines()]

    def test_point_is_saved_beside_the_raw_position(self):
        from tests.test_snap import seen
        record = self.add(self.book, 0, mark_id="A")
        self.assertEqual((7, *seen(0)), (record.snap["id"], record.x, record.y))
        self.assertEqual(7, self.rows()[0]["snap"]["id"])
        self.assertEqual(7, self.book.all()[0].snap["id"])

    def test_same_point_same_day_is_one_kibo_whatever_the_mark(self):
        self.assertIsNotNone(self.add(self.book, 0, mark_id="A"))
        self.assertIsNone(self.add(self.book, .5, after=3600, mark_id="B"))
        self.assertIsNotNone(self.add(self.book, 8, after=3600, mark_id="C"))          # 只隔 8 米，可是另一个点
        self.assertIsNotNone(self.add(self.book, 0, after=86400, mark_id="D"))         # 第二天又是新的一只
        self.assertEqual([7, 8, 7], [r.snap["id"] for r in self.book.all()])

    def test_two_kinds_on_one_point_are_two_kibo(self):
        self.add(self.book, 0, mark_id="A", kind="异色")
        self.assertIsNone(self.add(self.book, 0, mark_id="A2"))                        # 没认出类型的，当成同一只
        self.assertIsNotNone(self.add(self.book, 0, mark_id="B", kind="闪光"))
        self.assertEqual(["异色", "闪光"], [r.kind for r in self.book.all()])

    def test_kind_read_later_is_filled_in(self):
        self.add(self.book, 0, mark_id="A")
        self.add(self.book, 0, mark_id="A", kind="星彩")
        record, = self.book.all()
        self.assertEqual("星彩", record.kind)

    def test_unknown_kind_is_refused_when_written_but_not_when_read(self):
        """写法不对当场就说；以后新版多出来的类型，旧版读到了也不能把整份当成坏的。"""
        with self.assertRaisesRegex(ValueError, "闪光异色"):
            self.add(self.book, 0, mark_id="A", kind="闪光异色")
        self.assertFalse(self.path.exists())
        self.add(self.book, 0, mark_id="A", kind="异色闪光")
        self.path.write_text(self.path.read_text(encoding="utf-8").replace("异色闪光", "以后的新类型"), encoding="utf-8", newline="\n")
        self.assertIsNotNone(self.add(self.book, 8, mark_id="B"))
        self.assertEqual(["以后的新类型", None], [r.kind for r in self.book.all()])

    def test_better_match_from_the_map_replaces_a_vague_one(self):
        """地图那边看过好几眼，对得更准：传进来就用它的。"""
        self.add(self.book, 4, mark_id="A")
        self.assertNotIn("id", self.book.all()[0].snap)
        better = {"id": 7, "sure": .99, "version": "1"}
        self.add(self.book, 4, mark_id="A", snap=better)
        self.assertEqual(better, self.book.all()[0].snap)
        self.add(self.book, 4, mark_id="A")
        self.assertEqual(better, self.book.all()[0].snap)

    def test_seen_up_close_after_a_guess(self):
        """先照头上的标记推的，写着没看准过、永远不去对刷新点；后来近处看准了，分不清是哪个刷新点也要换掉那一句，以后换了资料好再对。"""
        from src.kibo.records import LOOSE
        unclear = {"why": "几个刷新点都像", "site": "群落", "version": "1"}
        self.add(self.book, 0, mark_id="A", snap=LOOSE)
        self.add(self.book, 4, mark_id="A", snap=unclear)
        self.assertEqual(unclear, self.rows()[0]["snap"])
        self.add(self.book, 4, mark_id="A", snap=LOOSE)
        self.assertEqual(unclear, self.rows()[0]["snap"], "倒过来不换")

    def test_upgrade_adds_points_and_touches_nothing_else(self):
        self.add(self.plain, 0, mark_id="A")
        self.add(self.plain, 30, mark_id="B")
        rows = self.rows()
        rows[0]["future"] = {"version": 8}
        original = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n{坏的\n"
        self.path.write_text(original, encoding="utf-8", newline="\n")
        with self.assertLogs("src.kibo.records", level="WARNING"):
            self.assertEqual([7, None], [r.snap.get("id") for r in self.book.all()])     # 没补之前，读出来也有
        self.assertEqual(original.encode(), self.path.read_bytes())                      # 只是读，不动文件
        self.assertEqual((2, 1), self.book.upgrade())
        new = self.path.read_bytes().split(b"\n")
        self.assertEqual("{坏的".encode(), new[2])
        for before, after in zip(rows, map(json.loads, new[:2])):
            self.assertEqual(before, {k: v for k, v in after.items() if k != "snap"})
        self.assertEqual((0, 0), self.book.upgrade())                                    # 再来一次没有要补的

    def test_new_data_moves_old_records_again(self):
        """换了新版资料，编号可能变，按原来的坐标重新对。"""
        from src.kibo import snap
        from tests.test_snap import SCALE, spawn
        self.add(self.book, 0, mark_id="A")
        newer = snap.Table([spawn(70, 0)], SCALE, "2")
        book = RecordBook(self.path, snapper=lambda region, spots: snap.fix(region, spots, newer))
        self.assertEqual((1, 1), book.upgrade())
        self.assertEqual((70, "2"), tuple(self.rows()[0]["snap"][k] for k in ("id", "version")))

    def test_no_data_leaves_everything_alone(self):
        self.add(self.plain, 0, mark_id="A")
        before = self.path.read_bytes()
        nothing = RecordBook(self.path, snapper=lambda region, spots: {"why": "本机没有刷新点资料"})
        self.assertEqual((0, 0), nothing.upgrade())
        self.assertEqual((0, 0), self.plain.upgrade())
        self.assertEqual(before, self.path.read_bytes())

    def test_only_the_players_own_book_uses_local_data(self):
        self.assertIsNone(self.plain.snapper)
        self.assertIsNotNone(RecordBook().snapper)


class RecordingShutdownTests(TestCase):
    def setUp(self):
        root = self.enterContext(TemporaryDirectory())
        self.rec = video.RunRecorder(root, clock=lambda: 1.)
        self.addCleanup(self.rec.close)
        self.image = np.zeros((36, 64, 3), dtype=np.uint8)
        self.entered, self.resume = Event(), Event()
        self.addCleanup(self.resume.set)

    def rows(self):
        return list(map(json.loads, (self.rec.folder / "log.jsonl").read_bytes().splitlines()))

    def block(self):
        self.entered.set()
        if not self.resume.wait(4):
            raise TimeoutError("测试超时")

    def test_full_queue_drains_before_log_closes_even_after_join_times_out(self):
        def encode(frame):
            self.block()
            return b"synthetic"

        with patch.object(video, "_burst_jpeg", side_effect=encode):
            self.rec._feed(1., None, self.image)
            self.assertTrue(self.entered.wait(2))
            try:
                for probe in (1, 2, 3):
                    self.rec.save_probe_burst(probe)
                self.assertTrue(self.rec._jobs.full())
                with patch.object(video, "_CLOSE_SECONDS", .02), self.assertLogs(video.logger) as messages:
                    self.rec.close()
                self.assertIn("未确认", messages.output[0])
                self.assertFalse(self.rec._log.closed)
                self.rec.event("迟到的事件")
                self.rec.save_probe_burst(4)
            finally:
                self.resume.set()
            self.rec.close()
        self.assertTrue(self.rec._log.closed)
        self.assertFalse(self.rec._worker.is_alive())
        self.assertEqual(self.rec._jobs.unfinished_tasks, 0)
        self.assertEqual([row["probe_burst"] for row in self.rows()],
                         [f"probe_{i:04d}_burst" for i in (1, 2, 3)])

    def test_delayed_frame_copy_cannot_start_worker_after_close(self):
        def copy(frame):
            self.block()
            return frame.copy()

        with patch.object(video, "_burst_image", side_effect=copy), ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.rec._feed, 1., None, self.image)
            self.assertTrue(self.entered.wait(2))
            self.rec.close()
            self.resume.set()
            pending.result(timeout=1)
        self.assertIsNone(self.rec._worker)
        self.assertEqual(self.rec._jobs.unfinished_tasks, 0)
        self.assertFalse(self.rec.tick(None, self.image))

    def test_blocked_foreground_write_keeps_ownership_until_finished(self):
        original = self.rec._log.write

        def save(line):
            self.block()
            return original(line)

        with patch.object(self.rec._log, "write", side_effect=save), ThreadPoolExecutor(1) as pool:
            pending = pool.submit(self.rec.event, "保留")
            self.assertTrue(self.entered.wait(2))
            with patch.object(video, "_CLOSE_SECONDS", .02), self.assertLogs(video.logger):
                self.rec.close()
            self.assertFalse(self.rec._log.closed)
            self.rec.event("迟到")
            self.resume.set()
            pending.result(timeout=1)
        self.rec.close()
        self.assertTrue(self.rec._log.closed)
        self.assertEqual([row["event"] for row in self.rows()], ["保留"])

    def test_disk_full_disables_append_and_does_not_raise_during_navigation(self):
        self.rec.event("完整")
        with patch.object(self.rec._log, "write", side_effect=OSError("模拟磁盘已满")) as write, \
                self.assertLogs(video.logger, level="WARNING"):
            self.rec.flight(x=1)
            self.rec.event("忽略")
            self.assertFalse(self.rec.tick(None))
        write.assert_called_once()
        self.rec.close()
        self.assertEqual([row["event"] for row in self.rows()], ["完整"])

    def test_unwritable_image_does_not_create_a_dangling_log_reference(self):
        with patch.object(Path, "write_bytes", side_effect=PermissionError()), \
                self.assertLogs(video.logger, level="WARNING"):
            self.assertTrue(self.rec.tick(None, self.image))
        self.rec.close()
        self.assertIsNone(self.rows()[0]["frame"])
        self.assertEqual(self.rec.count, 0)

    def test_parallel_events_and_duplicate_close(self):
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(self.rec.event, range(64)))
            list(pool.map(lambda _: self.rec.close(), range(16)))
        self.assertEqual(sorted(row["event"] for row in self.rows()), list(range(64)))
        self.assertTrue(self.rec._log.closed)
        self.rec.still("迟到", None)
        self.rec.save_probe_frame(None, 8)
        self.assertEqual(len(self.rows()), 64)
