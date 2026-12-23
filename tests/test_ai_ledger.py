"""问 AI 的账：每月、每天的上限，先按最多的算、再按对方报的改准，原文留 90 天、能全删，跨天跨月按北京时间。

文件都写在临时文件夹里，时间是假的，单价是编的。不联网。
"""
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from unittest.mock import patch

from src.kibo.ai import ledger as b
from src.kibo.records import BEIJING

PRICE = b.Price(2., 8., "2026-01-01")           # 编的
HUGE = 1_000_000


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M:%S").replace(tzinfo=BEIJING).timestamp()


class Case(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.now = Path(folder.name) / "ai", at("2026-12-22 10:31:05")
        self.book = self.make()

    def make(self, **more):
        return b.Ledger(self.folder, clock=lambda: self.now, **more)

    def once(self, use=(1000, 100), book=None, price=PRICE, **more):
        """问一次，发一回。"""
        with (book or self.book).open("配队", "某家", "某型号", price, **more) as page:
            self.send(page, "发出去的", "收回来的", use)

    @staticmethod
    def send(page, sent="发", got="收", use=(1000, 100), end="", most=(2000, 4000)):
        page.afford(*most)
        page.write(sent)
        page.settle(got, use, end)

    def files(self):
        """文件夹里有什么。账本的备份另有一条测试，这里不算。"""
        return sorted(p.name for p in self.folder.glob("*") if p.name != "spent.bak") if self.folder.exists() else []


class CountTests(Case):
    def test_starts_empty_and_writes_nothing(self):
        self.assertEqual(b.Spent(), self.book.month())
        self.assertEqual(b.Spent(), self.book.today())
        self.assertEqual([], self.book.rows())
        self.assertEqual([], self.files())

    def test_what_the_other_side_reports_is_what_counts(self):
        """先按最多的记上，对方报了用量再改准。"""
        with self.book.open("配队", "某家", "某型号", PRICE) as page:
            page.afford(2000, 4000)
            page.write("发")
            self.assertAlmostEqual((2000 * 2 + 4000 * 8) / HUGE, self.book.month().yuan, msg="还没回话，先按最多的算")
            page.settle("收", (1000, 100))
        self.assertEqual((1, 1000, 100), tuple(self.book.today())[:3])
        self.assertAlmostEqual((1000 * 2 + 100 * 8) / HUGE, self.book.today().yuan)

    def test_several_sends_in_one_question_are_one_time(self):
        with self.book.open("配队", "某家", "某型号", PRICE) as page:
            for _ in range(3):
                self.send(page, use=(10, 1), most=(10, 10))
        self.assertEqual((1, 30, 3), tuple(self.book.today())[:3])

    def test_no_report_keeps_the_most_it_could_be(self):
        """发出去了、没等到回话：对方多半照收钱，不能当没花。"""
        with self.book.open("配队", "某家", "某型号", PRICE) as page:
            self.send(page, got="", use=None, end="太慢")
        self.assertEqual((2000, 4000), tuple(self.book.today())[1:3])
        self.assertTrue(self.book.rows()[0]["guess"])

    def test_nothing_sent_is_no_time_and_no_money(self):
        with self.book.open("配队", "某家", "某型号", PRICE) as page:
            page.afford(2000, 4000)
            page.drop()
        self.assertEqual(b.Spent(), self.book.today())
        self.assertEqual([], self.book.rows())

    def test_forgetting_to_settle_still_counts(self):
        """中途出了错，没来得及结账：照最多的算着。"""
        with self.assertRaises(RuntimeError), self.book.open("配队", "某家", "某型号", PRICE) as page:
            page.afford(2000, 4000)
            raise RuntimeError
        self.assertEqual((1, 2000, 4000), tuple(self.book.today())[:3])

    def test_unknown_price_counts_words_not_money(self):
        for price in (None, b.Price(2., 8.)):           # 没写哪天核过的单价，当不知道
            self.once(price=price)
        month = self.book.month()
        self.assertEqual((2, 2000, 200, 0., 2), tuple(month))
        self.assertIsNone(self.book.rows()[0]["yuan"])
        self.assertIn("不知道单价", month.text)
        self.assertNotIn("元", month.text.replace("不知道单价", ""))

    def test_free_costs_nothing(self):
        self.once(price=None, free=True)
        self.assertEqual((1, 1000, 100, 0., 0), tuple(self.book.month()))
        self.assertIn("不花钱", self.book.month().text)

    def test_words_for_people(self):
        self.assertEqual("还没用过", b.Spent().text)
        self.assertIn("不到 1 分钱", b.Spent(1, 10, 10, .004).text)
        self.assertIn("约 0.03 元", b.Spent(1, 10, 10, .031).text)
        self.assertIn("另有一部分不知道单价", b.Spent(5, 10, 10, .5, 2).text)

    def test_it_survives_a_restart(self):
        self.once()
        self.assertEqual(self.book.month(), self.make().month())

    def test_two_threads_at_once(self):
        threads = [Thread(target=lambda: [self.once() for _ in range(5)]) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual((20, 20_000, 2_000), tuple(self.book.today())[:3])
        self.assertEqual(20, len(self.book.rows(99)))


class LimitTests(Case):
    def refused(self, book, word, **more):
        with self.assertRaises(b.Over) as caught:
            self.once(book=book, **more)
        self.assertIn(word, str(caught.exception))
        self.assertIn("先不问 AI 了", str(caught.exception))

    def test_defaults(self):
        self.assertEqual((10., 50), (self.book.month_yuan, self.book.day_times))

    def test_times_a_day(self):
        book = self.make(day_times=2)
        self.once(book=book)
        self.once(book=book)
        self.refused(book, "今天")
        self.assertEqual(2, book.today().times)
        self.now = at("2026-12-23 00:00:01")
        self.once(book=book)
        self.assertEqual(1, book.today().times)

    def test_money_a_month(self):
        book = self.make(month_yuan=.05)
        self.once(book=book, use=(2000, 4000))          # 一回最多约 0.036 元
        self.refused(book, "这个月")
        self.assertEqual(1, book.today().times, "没发出去的不占次数")
        self.assertEqual(1, len(book.rows()), "没发出去的没有原文")
        self.now = at("2027-01-01 00:00:01")
        self.once(book=book)

    def test_money_runs_out_halfway(self):
        book = self.make(month_yuan=.05)
        with self.assertRaises(b.Over), book.open("配队", "某家", "某型号", PRICE) as page:
            for _ in range(3):
                self.send(page, use=(2000, 4000))
        self.assertAlmostEqual(.036, book.month().yuan)

    def test_zero_means_never(self):
        self.refused(self.make(day_times=0), "今天")
        self.refused(self.make(month_yuan=0), "这个月")
        self.refused(self.make(month_yuan=0), "这个月", price=None)     # 不知道要花多少，就保证不了不花钱
        self.assertEqual([], self.make().rows())

    def test_zero_money_still_lets_the_free_one_through(self):
        self.once(book=self.make(month_yuan=0), price=None, free=True)
        self.assertEqual(1, self.book.today().times)

    def test_strange_limits_are_the_safe_way(self):
        """设置文件写坏了，不能变成没有上限。"""
        for bad in (float("nan"), float("inf"), -1, None, "很多", True):
            self.refused(self.make(day_times=bad), "今天")
            self.refused(self.make(month_yuan=bad), "这个月")

    def test_changing_the_limit_works_at_once(self):
        self.book.day_times = 1
        self.once()
        self.refused(self.book, "今天")
        self.book.day_times = 2
        self.once()

    def test_two_at_once_cannot_both_take_the_last_one(self):
        book, said = self.make(day_times=1), []
        with book.open("配队", "某家", "某型号", PRICE):
            try:
                book.open("配队", "某家", "某型号", PRICE).close()
            except b.Over as error:
                said.append(str(error))
        self.assertEqual(1, len(said))


class CalendarTests(Case):
    """都按北京时间。这台电脑的时区是别处的，也不能算错。"""

    def test_midnight_in_beijing_splits_the_day(self):
        self.now = at("2026-12-22 23:59:59")
        self.once()
        self.now += 2
        self.assertEqual(0, self.book.today().times)
        self.once()
        self.assertEqual(1, self.book.today().times)
        self.assertEqual(2, self.book.month().times)

    def test_a_question_across_midnight_is_not_never_used(self):
        self.now = at("2026-12-31 23:59:50")
        with self.book.open("配队", "某家", "某型号", PRICE) as page:
            self.now = at("2027-01-01 00:00:10")
            self.send(page)
        self.assertEqual(0, self.book.month().times)
        self.assertNotEqual("还没用过", self.book.month().text)

    def test_new_month_starts_from_nothing(self):
        self.now = at("2026-12-31 23:59:50")
        self.once()
        self.now = at("2027-01-01 00:00:10")
        self.assertEqual(b.Spent(), self.book.month())
        self.once()
        self.assertEqual(1, self.book.month().times)
        self.assertEqual({"sent-2026-12.jsonl", "sent-2027-01.jsonl", "spent.json"}, set(self.files()))
        self.assertEqual(["2027-01-01 00:00:10", "2026-12-31 23:59:50"], [row["at"] for row in self.book.rows()])

    def test_asked_before_midnight_answered_after(self):
        """跨着零点的那一次：先记上的那天要改回来，不能两天都算。"""
        self.now = at("2026-12-31 23:59:58")
        with self.book.open("配队", "某家", "某型号", PRICE) as page:
            page.afford(2000, 4000)
            page.write("发")
            self.now = at("2027-01-01 00:00:03")
            page.settle("收", (1000, 100))
        self.assertEqual(b.Spent(), self.book.month())
        self.assertEqual([("2026-12-31 23:59:58", "收")], [(row["at"], row["got"]) for row in self.book.rows()], "回话要和问的那句记在一起")
        self.now = at("2026-12-31 23:59:59")
        self.assertEqual((1, 1000, 100), tuple(self.book.month())[:3])


class SentTests(Case):
    def test_one_row_each_time_word_for_word(self):
        sent, got = '{"messages": ["带谁去？\\n"]}', '{"choices": []}  '
        with self.book.open("配队", "某家", "某型号", PRICE) as page:
            self.send(page, sent, got, (10, 1))
            self.send(page, sent, "", (0, 0), "对方太忙")
        new, old = self.book.rows()
        self.assertEqual((sent, got), (old["sent"], old["got"]), "一个字不改")
        self.assertEqual(("2026-12-22 10:31:05", "配队", "某家", "某型号", "", False), tuple(old[k] for k in ("at", "why", "who", "model", "end", "guess")))
        self.assertEqual("对方太忙", new["end"])
        self.assertEqual(old["talk"], new["talk"], "同一次提问的要看得出是一起的")

    def test_only_the_latest(self):
        for _ in range(4):
            self.once()
            self.now += 60
        self.assertEqual(["2026-12-22 10:34:05", "2026-12-22 10:33:05"], [row["at"] for row in self.book.rows(2)])

    def test_looks_only_at_the_end_of_a_big_file(self):
        """一个月可能攒下几十兆，打开那一页不该把每一行都读一遍。"""
        for _ in range(30):
            self.once()
        self.book.month()                       # 每天头一回要清旧的，先清过
        with patch.object(b.json, "loads", wraps=json.loads) as reading:
            self.assertEqual(2, len(self.book.rows(2)))
        self.assertLessEqual(reading.call_count, 5)

    def test_only_the_tail_is_read(self):
        for _ in range(12):
            self.once()
        with patch.object(b, "ROW_BYTES", 400):
            self.assertEqual(2, len(self.book.rows(2)))
            self.assertEqual(12, len(self.book.rows(99)), "尾巴里不够数，就从头读")

    def test_on_record_before_it_goes_out(self):
        """等回话的时候软件被关掉：发出去的那句也要看得到。"""
        page = self.book.open("配队", "某家", "某型号", PRICE)
        page.afford(2000, 4000)
        page.write("发出去的")
        row, = self.make().rows()
        self.assertEqual(("发出去的", "", True, "没等到回话"), (row["sent"], row["got"], row["guess"], row["end"]))
        page.settle("收回来的", (1000, 100))
        page.close()
        row, = self.make().rows()
        self.assertEqual(("发出去的", "收回来的", [1000, 100], ""), (row["sent"], row["got"], row["use"], row["end"]))

    def test_file_is_plain_utf8(self):
        self.once()
        raw = (self.folder / "sent-2026-12.jsonl").read_bytes()
        self.assertFalse(raw.startswith(b"\xef\xbb\xbf") or b"\r" in raw)
        self.assertIn("发出去的".encode(), raw)

    def test_kept_ninety_days(self):
        for day in ("2026-08-31", "2026-09-22", "2026-09-23", "2026-10-01"):
            self.now = at(f"{day} 08:00:00")
            self.once()
        self.now = at("2026-12-22 08:00:00")            # 90 天前是 9 月 23 日
        self.once()
        self.assertEqual(["2026-12-22", "2026-10-01", "2026-09-23"], [row["at"][:10] for row in self.book.rows()])
        self.assertNotIn("sent-2026-08.jsonl", self.files())
        self.assertEqual(1, len((self.folder / "sent-2026-09.jsonl").read_text("utf-8").splitlines()))

    def test_old_ones_go_even_if_nobody_asks(self):
        self.once()
        self.now = at("2027-06-01 08:00:00")
        self.assertEqual([], self.make().rows(), "三个月没问过，打开来看也不该还在")
        self.assertEqual(["spent.json"], self.files())

    def test_old_ones_go_even_if_nobody_opens_the_list(self):
        """问过几次就再也不用的人，三个月后也不该还留着。界面显示花了多少时顺手就清。"""
        self.once()
        self.now = at("2027-06-01 08:00:00")
        self.make().month()
        self.assertEqual(["spent.json"], self.files())

    def busy(self, name, times=99):
        """别的程序占着某个文件。"""
        real, left = Path.read_bytes, [times]

        def reading(path):
            if path.name.startswith(name) and left[0]:
                left[0] -= 1
                raise PermissionError("占着")
            return real(path)
        return patch.object(Path, "read_bytes", reading)

    def test_a_file_that_cannot_be_read_is_not_an_empty_one(self):
        """杀毒软件正好占着：不能当成空的删掉。"""
        self.now = at("2026-09-25 08:00:00")
        self.once()
        self.now = at("2026-12-22 08:00:00")
        with self.busy("sent-"), self.assertLogs(b.logger, "WARNING"):
            self.book.rows()
        self.assertIn("sent-2026-09.jsonl", self.files())
        self.assertEqual(1, len(self.book.rows()))

    def test_a_copy_left_halfway_is_wiped_too(self):
        """清旧的时候换文件没换成，会留下一份抄件，里面全是原文。"""
        for day in ("2026-09-22", "2026-09-24"):
            self.now = at(f"{day} 08:00:00")
            self.once()
        self.now = at("2026-12-22 08:00:00")
        with patch.object(Path, "replace", side_effect=PermissionError("占着")), self.assertLogs(b.logger, "WARNING"):
            self.book.rows()
        self.assertTrue(self.book.wipe())
        self.assertEqual(["spent.json"], self.files())
        (self.folder / "sent-2026-10.tmp").write_text("原文", "utf-8")
        self.make().month()
        self.assertEqual(["spent.json"], self.files())

    def test_wipe_removes_every_word_but_not_the_bill(self):
        """删一次就清零的话，上限就白设了。"""
        self.once()
        self.now = at("2027-01-05 08:00:00")
        self.once()
        self.assertTrue(self.book.wipe())
        self.assertEqual(["spent.json"], self.files())
        self.assertEqual([], self.book.rows())
        self.assertEqual(1, self.book.month().times)
        self.assertNotIn("发出去的", (self.folder / "spent.json").read_text("utf-8"))

    def test_wipe_says_when_something_is_left(self):
        self.once()
        with patch.object(b, "retry_busy", side_effect=PermissionError("别的程序开着")):
            self.assertFalse(self.book.wipe())

    def test_broken_line_is_skipped(self):
        self.once()
        with (self.folder / "sent-2026-12.jsonl").open("a", encoding="utf-8") as file:
            file.write("{写到一半断电\n[]\n")
        self.once()
        self.assertEqual(2, len(self.book.rows()))

    def test_the_row_after_a_half_written_one_is_not_lost(self):
        self.once()
        with (self.folder / "sent-2026-12.jsonl").open("a", encoding="utf-8") as file:
            file.write('{"at": "写到一半断电')
        self.once()
        self.assertEqual(2, len(self.book.rows()))


class BrokenBookTests(Case):
    def test_broken_bill_is_added_up_again_from_the_rows(self):
        self.once()
        self.once()
        before = self.book.month()
        for text in ("", "{", "[]", '{"days": {"2026-12-22": {"times": "很多"}}}', '{"days": {"2026-12-22": {"times": 1, "yuan": NaN}}}'):
            with self.subTest(text):
                (self.folder / "spent.json").write_text(text, "utf-8")
                self.assertEqual(before, self.make().month())

    def test_broken_bill_after_everything_was_wiped(self):
        """原文删了，账又坏了：还有一份备份，不能从零算起。"""
        self.once()
        before = self.book.month()
        self.book.wipe()
        for text in ("", "\0" * 100):
            (self.folder / "spent.json").write_text(text, "utf-8")
            self.assertEqual(before, self.make().month())
        (self.folder / "spent.json").unlink()
        self.assertEqual(before, self.make().month())

    def test_broken_bill_and_rows_that_cannot_be_read(self):
        self.once()
        for name in ("spent.json", "spent.bak"):
            (self.folder / name).write_text("{", "utf-8")
        real = Path.read_bytes
        with patch.object(Path, "read_bytes", lambda path: real(path) if not path.name.startswith("sent-") else self.fail_busy()), self.assertLogs(b.logger, "WARNING"), \
                self.assertRaises(b.Over):
            self.make().month()

    @staticmethod
    def fail_busy():
        raise PermissionError("占着")

    def test_cannot_write_then_do_not_ask(self):
        """记不上账就不发，不然上限管不住。"""
        with patch.object(b, "write_json", side_effect=OSError("满了")), self.assertLogs(b.logger, "WARNING"), self.assertRaises(b.Over) as caught:
            self.once()
        self.assertIn("记不上账", str(caught.exception))

    def test_cannot_read_then_do_not_ask(self):
        self.once()
        with patch.object(Path, "read_text", side_effect=PermissionError("别的程序占着")), self.assertLogs(b.logger, "WARNING"), self.assertRaises(b.Over):
            self.once()

    def test_row_that_cannot_be_written_does_not_lose_the_answer(self):
        with self.book.open("配队", "某家", "某型号", PRICE) as page:
            page.afford(2000, 4000)
            page.write("发")
            with self.full(), self.assertLogs(b.logger, "WARNING"):
                page.settle("收", (1000, 100))
        self.assertEqual((1, 1000, 100), tuple(self.book.today())[:3])

    @staticmethod
    def full():
        """硬盘满了：原有的读得出来，往后加写不进去。"""
        real = Path.open

        def opening(path, mode="r", *rest, **more):
            if "a" in mode:
                raise OSError("满了")
            return real(path, mode, *rest, **more)
        return patch.object(Path, "open", opening)

    def test_words_that_cannot_be_recorded_are_not_sent(self):
        """「发出去过什么」里看不到的，就不能发。"""
        with self.full(), self.assertLogs(b.logger, "WARNING"), self.assertRaises(b.Over) as caught, self.book.open("配队", "某家", "某型号", PRICE) as page:
            page.afford(2000, 4000)
            try:
                page.write("发")
            finally:
                page.drop()
        self.assertIn("记不上账", str(caught.exception))
        self.assertEqual(b.Spent(), self.book.today())


class GuessTests(unittest.TestCase):
    def test_words_are_guessed_on_the_high_side(self):
        self.assertEqual(0, b.words(""))
        self.assertGreaterEqual(b.words("字" * 100), 100)
        self.assertGreaterEqual(b.words("a" * 100), 25)
        self.assertLess(b.words("a" * 100), 100)


if __name__ == "__main__":
    unittest.main()
