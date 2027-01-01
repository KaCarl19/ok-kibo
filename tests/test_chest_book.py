"""今天的宝箱：哪几处看过、还剩几处。过了凌晨 4 点是一张白纸，一组够数了就不再去，换号各一份。"""
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from src.kibo import chest_book as book
from src.kibo.records import BEIJING


def at(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=BEIJING)


DAY = at("2026-12-24 09:00")


class Book(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(book, "FILE", self.root / "chests.json"))

    def ids(self, region="xysg", when=DAY, **more):
        return [spot.id for spot in book.todo(region, when, **more)]

    def states(self, region="xysg", when=DAY):
        return {spot.id: spot.state for spot in book.known(region, when) if spot.state}

    def of_group(self, group, region="fls"):
        return [spot.id for spot in book.todo(region, DAY) if spot.group == group]


class SpotTests(Book):
    def test_nothing_is_shown_yet(self):
        self.assertIs(True, book.READY)

    def test_what_comes_with_the_software(self):
        """设计第 1 节那张表：打掉、抓 56 处；不管它也是 56 处，2026-12-25 起旁边没路跑的也去，另加两处稳是宝箱怪的。2026-12-26 起多 3 处从上面下得去的、14 处从旁边进的。"""
        self.assertEqual([47, 49], [len(book.spots(region)) for region in ("xysg", "fls")])
        self.assertEqual([38, 45], [len(self.ids(region)) for region in ("xysg", "fls")])
        self.assertEqual([39, 46], [len(self.ids(region, leave=False)) for region in ("xysg", "fls")])
        self.assertEqual((), book.spots("xll"))
        self.assertEqual([], self.ids("xll"))
        self.assertEqual({3001101, 3002101}, {spot.id for region in ("xysg", "fls") for spot in book.spots(region) if spot.kind == book.MIMIC_ONLY})

    def test_leaving_the_mimics_alone_only_skips_the_sure_one(self):
        gone = {spot.id for spot in book.todo("fls", DAY, leave=False)} - set(self.ids("fls"))
        self.assertEqual({3002101}, gone)
        self.assertIn(102203, self.ids("fls"), "稳是宝箱的，没有路跑也去")

    def test_it_never_opens_the_terrain(self):
        """界面半秒问一次，新电脑上展开地形要十来秒。"""
        from src.kibo import game_data
        book._shipped.cache_clear()
        with patch.object(game_data, "packages", side_effect=AssertionError("不该去读地形")):
            self.assertTrue(book.spots("xysg"))
            self.assertTrue(book.tally("xysg", DAY).reach)


class NoteTests(Book):
    def test_four_in_the_morning_is_a_clean_sheet(self):
        book.note("xysg", 100905, book.OPENED, at("2026-12-24 03:59"))
        self.assertEqual({100905: book.OPENED}, self.states(when=at("2026-12-24 03:59")))
        self.assertEqual({}, self.states(when=at("2026-12-24 04:01")))
        self.assertIn(100905, self.ids(when=at("2026-12-24 04:01")))

    def test_a_picture_from_before_four_counts_for_the_day_before(self):
        """3 点半的画面，4 点 20 跑完才算账。"""
        book.note("xysg", 100905, book.SEEN, at("2026-12-24 03:30"))
        self.assertEqual({}, self.states(when=at("2026-12-24 04:20")))
        self.assertEqual({100905: book.SEEN}, self.states(when=at("2026-12-24 03:40")))

    def test_written_down_as_agreed(self):
        book.note("xysg", 100905, book.UNSURE, at("2026-12-24 09:12"), "旁边有特殊奇波")
        self.assertEqual({"schema": 1, "days": {"2026-12-24": {"xysg": {"100905": ["没看清", "2026-12-24T09:12:00+08:00", "旁边有特殊奇波"]}}}},
                         json.loads(book.FILE.read_text(encoding="utf-8")))
        spot, = (one for one in book.known("xysg", DAY) if one.state)
        self.assertEqual((at("2026-12-24 09:12"), "旁边有特殊奇波"), (spot.at, spot.why))

    def test_a_glimpse_never_hides_a_visit(self):
        book.note("xysg", 100905, book.NONE, at("2026-12-24 09:00"))
        book.note("xysg", 100905, book.SEEN, at("2026-12-24 10:00"))
        self.assertEqual({100905: book.NONE}, self.states())
        book.note("xysg", 100906, book.SEEN, at("2026-12-24 09:00"))
        book.note("xysg", 100906, book.OPENED, at("2026-12-24 09:30"))
        self.assertEqual(book.OPENED, self.states()[100906])

    def test_an_older_look_never_hides_a_newer_one(self):
        book.note("xysg", 100905, book.OPENED, at("2026-12-24 10:00"))
        book.note("xysg", 100905, book.UNSURE, at("2026-12-24 09:00"))
        self.assertEqual({100905: book.OPENED}, self.states())

    def test_a_week_is_kept(self):
        for day in range(10, 20):
            book.note("xysg", 100905, book.OPENED, at(f"2026-12-{day} 09:00"))
        self.assertEqual([f"2026-12-{day}" for day in range(13, 20)], sorted(json.loads(book.FILE.read_text(encoding="utf-8"))["days"]))


class QuotaTests(Book):
    """照每天的名额倒推哪一处一定有。数是 2026-12-25 两趟实机的：弗利斯 1022 组名额 7，找到 5，说不清的正好 2 处，102207 照片上看得见箱子。102102 那时软件去不了，照没看清算。"""
    FLS = {book.OPENED: (102301, 102204, 102210, 102202, 102303, 102107, 102108, 102009, 102007, 102012, 102105, 102308, 102205, 102208, 102113, 102010),
           book.NONE: (102211, 102304, 102302, 102203, 102209, 102206, 102109, 102110, 102310, 102111, 102013, 102001),
           book.UNSURE: (102305, 102311, 102104, 102306, 102004, 102207, 102102), book.MIMIC: (102309,)}

    CITY = 102002, 102003, 102005, 102008, 102011          # 那天还去不了的，后来放开了

    def rows(self, spots, **states):
        """states：编号 → 怎样，没写的没看过。"""
        return tuple(book.replace(spot, state=states.get(f"n{spot.id}", "")) for spot in spots)

    def trip(self, **more):
        states = {f"n{id}": state for state, ids in self.FLS.items() for id in ids} | more
        return self.rows([book.replace(spot, closed="在禁飞区里", side=None) if spot.id in self.CITY else spot for spot in book.spots("fls")], **states)          # 那时候城里还去不了

    def test_a_whole_trip(self):
        """去不了的也可能有，要算进分母。"""
        chance = book.chance("fls", self.trip(**dict.fromkeys(("n102103", "n102106", "n102112", "n102307"), book.UNSURE)))         # 2026-12-27 放开禁飞圈以后去得了的，去过没看清
        self.assertEqual({1020: 4 / 7, 1021: 4 / 6, 1022: 1., 1023: 3 / 4, 30021: 1.}, chance)

    def test_an_empty_one_that_cannot_be(self):
        """名额比说不清的还多：有一处「没有」对不上。"""
        self.assertEqual(2., book.chance("fls", self.trip(n102207=book.NONE))[1022])
        none = {f"n{spot.id}": book.NONE for spot in book.spots("fls") if spot.group == 1022}
        self.assertEqual(float("inf"), book.chance("fls", self.trip(**none))[1022])

    def test_a_group_that_was_not_finished_says_nothing(self):
        """中途停下的：还有去得了、没去过的，不倒推。只是路过看见的也算没去过。"""
        for state in ("", book.SEEN):
            self.assertNotIn(1022, book.chance("fls", self.trip(n102211=state)))
        self.assertNotIn(30021, book.chance("fls", self.trip(), leave=False), "要去打的，那只宝箱怪就是还没去")

    def test_a_group_that_gave_all_says_nothing(self):
        self.assertNotIn(1022, book.chance("fls", self.trip(n102207=book.OPENED, n102211=book.FAILED)))


class LeftTests(Book):
    def test_glimpses_do_not_fill_a_group(self):
        """1007 组每天出 4 个。认错四处不能把整组挡掉；看见过的排在前面先去。"""
        mine = self.of_group(1007, "xysg")
        for one in mine[-4:]:
            book.note("xysg", one, book.SEEN, DAY)
        self.assertEqual(sorted(mine), sorted(self.of_group(1007, "xysg")))
        self.assertEqual(set(mine[-4:]), set(self.ids()[:4]))

    def test_a_group_that_gave_all_it_has_is_done(self):
        """1010 组每天 4 个：亲自到过、那里真有东西的凑够 4 处，剩下的不用看了。"""
        mine = [spot.id for spot in book.spots("xysg") if spot.group == 1010]
        for one, state in zip(mine, (book.OPENED, book.MIMIC, book.FAILED, book.NONE, book.UNSURE)):
            book.note("xysg", one, state, DAY)
        left = self.of_group(1010, "xysg")
        self.assertTrue(left, "没有的、没看清的不占名额")
        self.assertFalse(set(mine[:5]) & set(left))
        book.note("xysg", mine[5], book.OPENED, DAY)
        self.assertEqual([], self.of_group(1010, "xysg"))
        self.assertTrue(self.of_group(1007, "xysg"), "别的组照去")

    def test_unclear_ones_wait_until_asked(self):
        one, two, three = self.ids("fls")[:3]
        book.note("fls", one, book.UNSURE, DAY)
        book.note("fls", two, book.FAILED, DAY)
        book.note("fls", three, book.NONE, DAY)
        self.assertFalse({one, two, three} & set(self.ids("fls")))
        again = set(self.ids("fls", again=True))
        self.assertTrue({one, two} <= again)
        self.assertNotIn(three, again)

    def test_a_chest_known_to_be_there_is_worth_going_back_for(self):
        """满了的组里，没开成的那一处宝箱还在；没看清的那处就不用去了。"""
        mine = [spot.id for spot in book.todo("xysg", DAY) if spot.group == 1007]
        states = [book.OPENED] * 3 + [book.FAILED, book.UNSURE]
        for one, state in zip(mine, states):
            book.note("xysg", one, state, DAY)
        self.assertEqual([mine[3]], [spot.id for spot in book.todo("xysg", DAY, again=True) if spot.group == 1007])
        self.assertEqual(1, book.tally("xysg", DAY).odd)

    def test_the_ones_with_a_special_kibo_beside_are_told_apart(self):
        """旁边有特殊奇波、没去开的，单独数得出来；还算在 odd 里，再去看看的时候照样去。以前存下的、后面添过一句的也认得。"""
        near = "旁边有特殊奇波"
        why = [(book.UNSURE, near), (book.UNSURE, f"{near}。照今天的名额算，那里应该有一个"), (book.UNSURE, "看不清旁边有没有特殊奇波"), (book.FAILED, "够不着宝箱"), (book.OPENED, "")]
        for spot, (state, words) in zip(self.ids("fls")[:30:6], why):
            book.note("fls", spot, state, DAY, words)
        told = book.tally("fls", DAY)
        self.assertEqual((4, 2), (told.odd, told.special))
        self.assertEqual([True, True, False, False, False], [book.by_special(*row) for row in why])
        self.assertEqual([f"没去开，{near}", f"没去开，{near}。照今天的名额算，那里应该有一个", "没看清，看不清旁边有没有特殊奇波", "没开成，够不着宝箱", "开了"], [book.said(*row) for row in why])

    def test_the_numbers_on_the_page(self):
        one, two, three, four, five = self.ids("fls")[:30:6]
        for spot, state in ((one, book.OPENED), (two, book.OPENED), (three, book.MIMIC), (four, book.UNSURE), (five, book.SEEN)):
            book.note("fls", spot, state, DAY)
        told = book.tally("fls", DAY)
        self.assertEqual((2, 1, 1, 4, 41, 45), (told.opened, told.mimics, told.odd, told.looked, told.left, told.reach))
        self.assertEqual([16.1, 28.1], [round(book.tally(region, DAY).daily, 1) for region in ("xysg", "fls")])
        self.assertEqual([17.1, 29.1], [round(book.tally(region, DAY, leave=False).daily, 1) for region in ("xysg", "fls")], "每天固定的那只宝箱怪也算一个")

    def test_the_time_for_looking_at_mimics(self):
        """一处平均多花几分钟去看宝箱怪：五箱里大约一箱是它；没路跑的要传送走再飞回来，久一点。选了去看每天必有的那两处的，也算。关了就是 0。"""
        for region in ("xysg", "fls"):
            plain, all_of_them = (book.tally(region, DAY, leave=leave) for leave in (True, False))
            self.assertTrue(.02 < plain.look < .25, (region, plain.look))
            self.assertGreater(all_of_them.look, plain.look)
        self.assertGreater(book.LOOK_S[1], book.LOOK_S[0])
        with patch.object(book, "LOOK_MIMIC_S", 0.):
            self.assertEqual(0., book.tally("xysg", DAY).look)

    def test_the_town_counts_only_where_it_can_be_entered(self):
        """弗利斯城要换成单人模式才飞得进去。不会换的（退回关掉了、外服）城里那四处别算在还剩的里面，不然永远清不到零。"""
        from src.kibo import no_go
        town = {102002, 102003, 102008, 102011}
        self.assertEqual(town, town & set(self.ids("fls")))
        for closed in (patch.object(no_go, "CITY_OPEN", False), patch("src.kibo.game_version.server", return_value="ja")):
            with closed:
                self.assertEqual(set(), town & set(self.ids("fls")))
                self.assertIn("在禁飞区里", {spot.closed for spot in book.spots("fls") if spot.id in town})
        self.assertEqual(town, town & set(self.ids("fls")))

    def test_the_hopeless_mimic_comes_last(self):
        self.assertEqual(3001101, self.ids(leave=False)[-1])


class FileTests(Book):
    def test_a_half_written_file_leaves_the_old_one(self):
        book.note("xysg", 100905, book.OPENED, DAY)
        before = book.FILE.read_bytes()
        with patch.object(book, "replace_file", side_effect=OSError("断电")), self.assertRaises(OSError):
            book.note("xysg", 100906, book.OPENED, DAY)
        self.assertEqual(before, book.FILE.read_bytes())

    def test_a_broken_file_is_kept_aside(self):
        for bad in ("{坏了", "[]", '{"schema": 1, "days": {"2026-12-24": {"xysg": {"100905": ["开了"]}}}}',
                    '{"schema": 1, "days": {"2026-12-24": {"xysg": {"100905": ["开了", "不是时间", ""]}}}}'):
            with self.subTest(bad):
                book.FILE.write_text(bad, encoding="utf-8")
                with self.assertLogs(book.logger):
                    self.assertEqual({}, self.states())
                kept, = [path for path in self.root.iterdir() if path != book.FILE]
                self.assertEqual(bad, kept.read_text(encoding="utf-8"))
                self.assertFalse(book.FILE.exists())
                kept.unlink()
                book.note("xysg", 100905, book.OPENED, DAY)
                self.assertEqual({100905: book.OPENED}, self.states())

    def test_a_file_someone_holds_is_not_written_over(self):
        """一时读不出来，不能当成空的再写回去：今天记过的就全没了。"""
        book.note("xysg", 100905, book.OPENED, DAY)
        before = book.FILE.read_bytes()
        with patch.object(Path, "read_bytes", side_effect=PermissionError("正被占着")):
            self.assertEqual({}, self.states())
            with self.assertRaises(OSError):
                book.note("xysg", 100906, book.OPENED, DAY)
        self.assertEqual(before, book.FILE.read_bytes())

    def test_who_has_an_older_count_can_tell_empty_from_unreadable(self):
        """平常读不出来当没记过；手里有旧账的说一声 strict，读不出来和空账就分得开。"""
        book.note("xysg", self.ids()[0], book.OPENED, DAY)
        with patch.object(book, "_read", side_effect=PermissionError("占着")):
            self.assertEqual({}, self.states())
            for ask in (book.known, book.todo, book.tally):
                with self.assertRaises(OSError):
                    ask("xysg", DAY, strict=True)
        book.FILE.unlink()
        self.assertEqual(0, book.tally("xysg", DAY, strict=True).looked)

    def test_the_stamp_says_when_to_count_again(self):
        with patch.object(book, "now", lambda: at("2026-12-24 03:59")):
            first = book.stamp()
            self.assertEqual(first, book.stamp())
            book.note("xysg", 100905, book.OPENED, at("2026-12-24 03:59"))
            second = book.stamp()
            self.assertNotEqual(first, second)
        with patch.object(book, "now", lambda: at("2026-12-24 04:00")):
            self.assertNotEqual(second, book.stamp())

    def test_two_accounts_keep_two_books(self):
        from src.kibo import account
        accounts = account.Accounts(self.root)
        big, small = map(accounts.id_of, ("123456789", "987654321"))
        accounts.turn(big)
        book.note("xysg", 100905, book.OPENED, DAY)
        accounts.turn(small)
        self.assertEqual({}, self.states())
        book.note("xysg", 100906, book.NONE, DAY)
        accounts.turn(big)
        self.assertEqual({100905: book.OPENED}, self.states())
        accounts.turn(small)
        self.assertEqual({100906: book.NONE}, self.states())


if __name__ == "__main__":
    unittest.main()
