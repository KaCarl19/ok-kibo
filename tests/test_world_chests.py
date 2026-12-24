"""每日宝箱以外的宝箱：随包那一份收得对不对，标过的丢不丢。账放在临时文件夹，不碰用户自己的。"""
from collections import Counter
from datetime import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from src.kibo import chest_book, susu, world_chests as book
from src.kibo.records import BEIJING

REGIONS = "xysg", "fls", "xll"
WHEN = datetime(2026, 12, 24, 9, 12, 3, tzinfo=BEIJING)
A, B, C = "100:1500128", "100:300300", "101:4100001"         # 前两个是真的编号，第三个只在账里


class ShippedTests(unittest.TestCase):
    def test_every_place_is_on_the_map(self):
        """设计第 1 节那张表。"""
        on_map = {point.sid for point in susu.load().points}
        ids = [id for sid in on_map if (id := book.id_of(sid))]
        self.assertEqual(len(ids), len(set(ids)), "两个大类里编号撞了，就分不清是哪一处")
        self.assertEqual([187, 166, 9], [len(book.places(region)) for region in REGIONS])
        for region in REGIONS:
            self.assertLessEqual(book.sids(region), on_map)
            for place in book.places(region):
                self.assertEqual((region, place), (place.point.region, book.of(place.point)))
                self.assertIn(place.group, book.GROUPS)
        kinds = {region: Counter(place.group for place in book.places(region)) for region in REGIONS}
        self.assertEqual({"walk": (58, 9, 8), "lock": (6, 6, 0), "gate": (8, 0, 0), "follow": (13, 19, 0), "fight": (43, 57, 0), "puzzle": (28, 25, 0),
                          "game": (31, 50, 1)}, {group: tuple(kinds[region][group] for region in REGIONS) for group in book.GROUPS})
        self.assertEqual(set(book.KINDS), {place.point.sub for region in REGIONS for place in book.places(region)}, "写了怎么分的，每样都真有")
        self.assertEqual(525, sum(len(place.boxes) for region in REGIONS for place in book.places(region)))

    def test_pillars_and_photo_spots_are_not_chests(self):
        """同一种里有的不出箱子，只看种类会认错。"""
        points = susu.load().points
        altars = [point for point in points if point.sub == "辉印祭坛"]
        self.assertEqual((23, 7), (len(altars), sum(book.of(point) is not None for point in altars)))
        self.assertTrue(all(book.of(point) is None for point in points if point.sub not in book.KINDS))
        self.assertEqual("", book.id_of("boss.12~100"))
        self.assertIsNone(book.of(None))

    def test_no_daily_or_quest_chest(self):
        """每天换地方的在「每天刷新」里，任务里的会让人白跑。"""
        mine = {place.id for region in REGIONS for place in book.places(region)}
        daily = json.loads(chest_book.SHIPPED.read_text(encoding="utf-8"))
        self.assertFalse(mine & {f"{scene}:{spot[0]}" for scene, region in ((100, "xysg"), (101, "fls")) for spot in daily[region]["spots"]})
        self.assertFalse(mine & {"100:600373", "101:4100192"})

    def test_height_is_told_for_the_point_on_the_map(self):
        """这一处的箱子在高处，图上那个点在地底下。人是照图上的点走的。"""
        place = next(place for place in book.places("xysg") if place.id == "100:400352")
        self.assertLess(place.high, 0)
        self.assertIn(book.BOX, [stop.what for stop in place.stops])
        highs = [place.high for region in REGIONS for place in book.places(region)]
        self.assertEqual((59, 3), (sum(high > 0 for high in highs), sum(high < 0 for high in highs)))

    def test_what_to_see_first_is_near_by(self):
        """换算错了会画到别处去。和这一处隔得最远的是跟着草走的，不到 700 米。"""
        from apmap.bsm.render import METERS_PER_PIXEL
        for region in REGIONS:
            for place in book.places(region):
                for stop in place.stops:
                    metres = ((stop.x - place.point.x) ** 2 + (stop.y - place.point.y) ** 2) ** .5 * METERS_PER_PIXEL[region]
                    self.assertLess(metres, 700, place.id)
                    if stop.what == book.BOX:
                        self.assertGreater(metres, 29, place.id)
        lock = next(place for place in book.places("xysg") if place.id == A)
        self.assertEqual([book.CRYSTAL] * 3 + [book.CONSOLE], [stop.what for stop in lock.stops])

    def test_every_place_has_an_area(self):
        self.assertEqual({"夏露露村"}, {place.area for place in book.places("xll")}, "只有一个名字，界面上就不摆「哪一带」")
        self.assertEqual(14, sum(place.area == book.ELSEWHERE for place in book.places("fls")))
        self.assertGreater(len({place.area for place in book.places("xysg")}), 3)

    def test_without_the_file_there_are_none(self):
        """随包文件坏了、没了：一处都没有，别的地方不能跟着坏。"""
        for text in (None, "{", '{"places":[["100:1"]],"was":{}}'):
            with self.subTest(text), tempfile.TemporaryDirectory() as folder, patch.object(book, "SHIPPED", Path(folder) / "x.json"):
                if text:
                    book.SHIPPED.write_text(text, encoding="utf-8")
                self.fresh()
                self.addCleanup(self.fresh)
                with self.assertLogs(book.logger, "WARNING"):
                    self.assertEqual((), book.places("xysg"))
                self.assertEqual(frozenset(), book.sids("xysg"))

    @staticmethod
    def fresh():
        for cached in (book._shipped, book.places, book.sids):
            cached.cache_clear()


class BookTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(book, "FILE", self.root / "world_chests.json"))
        self.bak = self.root / "world_chests.json.bak"

    def renamed(self, **was):
        """假装随包文件里写着这几个编号改过。"""
        self.enterContext(patch.object(book, "_shipped", lambda: ({}, {old.replace("_", ":"): new for old, new in was.items()})))

    def test_marks_survive(self):
        with patch.object(book, "replace_file", wraps=book.replace_file) as saved:
            book.mark([A, B, C], True, when=WHEN)
            saved.assert_called_once()                              # 一次几处只写一次
        self.assertEqual(dict.fromkeys((A, B, C), ("2026-12-24T09:12:03+08:00", "你")), book.opened())
        book.mark([B], False)
        self.assertEqual({A, C}, set(book.opened()), "随包里没有的编号也留着")
        book.mark([B], False)                                       # 本来就没标的，再取消一次也没事
        self.assertEqual({A, C}, set(book.opened()))

    def test_an_old_number_counts_as_the_new_one(self):
        """编号改过两回，跳着更新的人标过的也要接上。取消以后不能又从旧编号接回来。"""
        book.mark(["100:1", "100:7"], True, when=WHEN)
        self.renamed(**{"100_1": "100:2", "100_2": "100:3"})
        self.assertEqual({"100:3", "100:7"}, set(book.opened()))
        text = book.FILE.read_text(encoding="utf-8")
        book.mark(["100:3"], True)
        self.assertEqual(text, book.FILE.read_text(encoding="utf-8"), "已经算开过的，不再记一笔")
        book.mark(["100:3"], False)
        self.assertEqual({"100:7"}, set(book.opened()))

    def test_numbers_that_point_at_each_other_do_not_hang(self):
        self.renamed(**{"100_1": "100:2", "100_2": "100:1"})
        book.mark(["100:1"], True)
        self.assertEqual(1, len(book.opened()))

    def test_marking_again_keeps_the_first_time(self):
        book.mark([A], True, when=WHEN)
        book.mark([A, B], True, by="软件", when=WHEN.replace(hour=20))
        self.assertEqual((("2026-12-24T09:12:03+08:00", "你"), ("2026-12-24T20:12:03+08:00", "软件")), (book.opened()[A], book.opened()[B]))

    def test_nothing_is_written_while_accounts_are_moving(self):
        """换号换到一半，这会儿写的会跟着旧号的东西挪走。"""
        book.mark([A], True, when=WHEN)
        before = book.FILE.read_bytes()
        (self.root / "accounts").mkdir()
        moving = self.root / "accounts/moving.json"
        moving.write_text("{}", encoding="utf-8")
        with self.assertRaises(OSError):
            book.mark([B], True)
        self.assertEqual(before, book.FILE.read_bytes())
        moving.unlink()
        book.mark([B], True)
        self.assertEqual({A, B}, set(book.opened()))

    def test_a_broken_book_falls_back(self):
        """正本写坏了、没了，都还有上一份。坏的改名留着。"""
        book.mark([A], True, when=WHEN)
        book.mark([B], True, when=WHEN)
        good = book.FILE.read_bytes()
        for text in (good[:len(good) // 2], b'{"opened": {"100:1": ["yesterday", "x"]}}', b"[]"):
            with self.subTest(text):
                book.FILE.write_bytes(text)
                with self.assertLogs(book.logger, "WARNING"):
                    self.assertEqual({A}, set(book.opened()))
                self.assertIn(text, [path.read_bytes() for path in self.root.glob("world_chests.bad_*")])
                self.assertEqual({A}, set(book.opened()), "再读一次还在")
        book.mark([C], True, when=WHEN)                              # 正本没了，接着备份往下记
        self.assertEqual({A, C}, set(book.opened()))
        book.FILE.unlink()
        self.assertEqual({A}, set(book.opened()))
        self.bak.write_bytes(b"\0" * 40)
        with self.assertLogs(book.logger, "WARNING"):
            self.assertEqual({}, book.opened(), "两份都坏了才当一处没标过")

    def test_never_writes_over_a_book_it_could_not_read(self):
        """文件一时被别的程序占着：读不出来不等于没有，拿空的盖上去就全丢了。"""
        book.mark([A], True, when=WHEN)
        before, real = book.FILE.read_bytes(), Path.read_bytes

        def busy(path):
            if path == book.FILE:
                raise PermissionError("占着")
            return real(path)
        with patch.object(Path, "read_bytes", busy):
            with self.assertRaises(OSError):
                book.opened()
            with self.assertRaises(OSError):
                book.mark([B], True)
        self.assertEqual(before, book.FILE.read_bytes())

    def test_a_full_disk_changes_nothing(self):
        book.mark([A], True, when=WHEN)
        with patch.object(book.os, "fsync", side_effect=OSError("满了")), self.assertRaises(OSError):
            book.mark([B], True)
        self.assertEqual({A}, set(book.opened()))


if __name__ == "__main__":
    unittest.main()
