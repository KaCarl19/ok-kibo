"""配过的手机、配对用的 6 位数、哪些算家里的地址。全是纯判断，文件写在临时文件夹里。"""
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import stat
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.kibo.phone import net
from src.kibo.phone.book import Book, Full, MOST_PHONES, Pairing, Resting, called


class Clock:
    def __init__(self):
        self.at = 1000.

    def __call__(self):
        return self.at


class Homes(unittest.TestCase):
    def test_only_home_networks(self):
        for ip in ("10.0.0.7", "172.16.0.1", "172.31.255.254", "192.168.1.5"):
            self.assertTrue(net.is_home(ip), ip)
        for ip in ("8.8.8.8", "172.32.0.1", "172.15.9.9", "192.169.1.1", "100.64.0.3", "169.254.3.4", "127.0.0.1", "0.0.0.0", "::1", "::ffff:192.168.1.5", "fe80::1", "", "192.168.1", "192.168.1.5 "):
            self.assertFalse(net.is_home(ip), ip)

    def test_best_address_first_and_nothing_else(self):
        with patch.object(net, "_mine", return_value=["169.254.1.1", "10.8.0.2", "26.3.4.5", "192.168.1.5"]):
            with patch.object(net, "_ranked", return_value=["192.168.1.5", "169.254.1.1", "26.3.4.5", "10.8.0.2", "192.168.1.5"]):
                self.assertEqual(["192.168.1.5", "10.8.0.2"], net.addresses())
            with patch.object(net, "_ranked", return_value=["192.168.1.5", "192.168.1.77"]):
                self.assertEqual(["192.168.1.5", "10.8.0.2"], net.addresses(), "排漏了的补在后面，刚没了的不要")
            with patch.object(net, "_ranked", side_effect=RuntimeError("排不出来")), patch.object(net.logger, "warning"):
                self.assertEqual(["10.8.0.2", "192.168.1.5"], net.addresses())

    def test_one_address_needs_no_ranking(self):
        """多数电脑只有一个，排先后那一步要开 PowerShell，慢的时候八九秒。"""
        with patch("apmap.bsm.lan.windows_lan_ranks", return_value={"192.168.1.5": 0, "172.20.0.1": 3}):
            self.assertEqual([True, False, True], [net.real(ip) for ip in ("192.168.1.5", "172.20.0.1", "192.168.9.9")], "问不出来的当是，不为它换")
        with patch.object(net, "_ranked") as ranked:
            for mine, found in ((["192.168.1.5", "169.254.1.1"], ["192.168.1.5"]), (["8.8.8.8"], []), ([], [])):
                with patch.object(net, "_mine", return_value=mine):
                    self.assertEqual(found, net.addresses())
            ranked.assert_not_called()

    def test_a_broken_lookup_is_no_network(self):
        with patch.object(net, "_mine", side_effect=OSError("没有网卡")), patch.object(net.logger, "warning"):
            self.assertEqual([], net.addresses())
        with patch.object(net.socket, "gethostbyname_ex", side_effect=OSError("查不到")):
            self.assertIsNone(net.still_here("192.168.1.5"), "问不出来，不能当成换了地址")


class Kept(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "configs" / "kibo_phones.json"
        self.book = Book(self.path)

    def test_starts_closed_and_empty(self):
        self.assertEqual((False, ()), (self.book.on, self.book.phones))
        self.assertFalse(self.path.exists(), "没点过开，一个文件都不写")

    def test_only_the_hash_is_on_disk(self):
        key = self.book.add("iPhone")
        self.assertGreaterEqual(len(key), 43)
        text = self.path.read_text("utf-8")
        self.assertNotIn(key, text)
        self.assertIn(self.book.phones[0].hash, text)
        self.assertNotIn(key, repr(self.book.phones))

    def test_remembers_after_a_restart(self):
        key = self.book.add("iPhone")
        self.book.put(on=True, port=8795, address="192.168.1.5")
        again = Book(self.path)
        self.assertEqual((True, 8795, "192.168.1.5"), (again.on, again.port, again.address))
        self.assertEqual("iPhone", again.find(key).name)

    def test_wrong_keys(self):
        key = self.book.add("iPhone")
        for bad in ("", key[:-1], key + "A", key.swapcase(), "钥匙", None, self.book.phones[0].hash):
            self.assertIsNone(self.book.find(bad), bad)

    def test_dropped_one_is_out_at_once(self):
        one, two = self.book.add("iPhone"), self.book.add("安卓手机")
        self.assertTrue(self.book.drop(self.book.find(one).id))
        self.assertIsNone(self.book.find(one))
        self.assertIsNotNone(self.book.find(two))
        self.assertIsNone(Book(self.path).find(one))
        self.assertFalse(self.book.drop("没有这台"))

    def test_same_kind_gets_a_number(self):
        for _ in range(3):
            self.book.add("安卓手机")
        self.assertEqual(["安卓手机", "安卓手机 2", "安卓手机 3"], [one.name for one in self.book.phones])
        self.book.drop(self.book.phones[1].id)
        self.book.add("安卓手机")
        self.assertEqual(["安卓手机", "安卓手机 3", "安卓手机 2"], [one.name for one in self.book.phones])

    def test_not_more_than_ten(self):
        for _ in range(MOST_PHONES):
            self.book.add("iPhone")
        with self.assertRaises(Full):
            self.book.add("iPhone")

    def test_not_saved_is_not_paired(self):
        """硬盘满了：没记下来的，不能当成配上了，也不能留在内存里。"""
        with patch("src.kibo.phone.book.write_json", side_effect=OSError("满了")), self.assertRaises(OSError):
            self.book.add("iPhone")
        self.assertEqual((), self.book.phones)
        key = self.book.add("iPhone")
        with patch("src.kibo.phone.book.write_json", side_effect=OSError("满了")):
            self.assertTrue(self.book.drop(self.book.phones[0].id), "他要删的，写不进去也马上不认")
        self.assertIsNone(self.book.find(key))

    @contextmanager
    def stuck(self):
        """写不进去，旧的那份也删不掉、倒不空：文件正被别的程序占死。"""
        busy = PermissionError(13, "占着")
        with patch.object(Path, "unlink", side_effect=busy), patch.object(Path, "open", side_effect=busy), patch("src.kibo.phone.book.write_json", side_effect=OSError("满了")):
            yield

    def test_a_deletion_that_cannot_be_written_takes_the_old_file_away(self):
        """硬盘满了写不进去，可是删得掉：旧的那份删了，重开以后一台都不认，删掉的那台回不来。别的手机要重新配，说得出来。"""
        lost, other = self.book.add("iPhone"), self.book.add("iPad")
        self.book.put(on=True)
        with patch("src.kibo.phone.book.write_json", side_effect=OSError("满了")):
            self.book.drop(self.book.find(lost).id)
            self.assertFalse(self.path.exists())
            self.assertEqual(("gone",), self.book.owed)
            self.assertIsNotNone(self.book.find(other), "别的手机这一次照用")
            again = Book(self.path)
            self.assertEqual((False, None, None), (again.on, again.find(lost), again.find(other)))
            self.assertEqual(("gone",), self.book.retry())
        self.assertEqual((), self.book.retry())
        again = Book(self.path)
        self.assertEqual((True, None), (again.on, again.find(lost)))
        self.assertIsNotNone(again.find(other), "后来写进去了，就不用重新配")

    def test_the_last_one_needs_nothing_more(self):
        """删的是最后一台、开关也关着：旧的那份删了就齐了，没有别的要说。"""
        self.book.add("iPhone")
        with patch("src.kibo.phone.book.write_json", side_effect=OSError("满了")):
            self.book.drop(self.book.phones[0].id)
            self.assertEqual((), self.book.owed)
        self.assertFalse(self.path.exists())

    def test_turning_it_off_takes_the_old_file_away_too(self):
        """关了没写进去的：下次打开软件不许自己又打开。"""
        self.book.add("iPhone")
        self.book.put(on=True)
        with patch("src.kibo.phone.book.write_json", side_effect=OSError("满了")):
            self.book.put(on=False)
            self.assertEqual(("gone",), self.book.owed)
        self.assertEqual((False, ()), (Book(self.path).on, Book(self.path).phones))

    def test_cannot_be_taken_away_is_emptied(self):
        """别的程序开着它、不让删，可是还能写：倒空，也是一台都不认。"""
        key = self.book.add("iPhone")
        self.book.put(on=True)
        with patch("src.kibo.phone.book.write_json", side_effect=OSError("占着")), patch.object(Path, "unlink", side_effect=PermissionError(13, "占着")):
            self.book.drop(self.book.phones[0].id)
        self.assertEqual(0, self.path.stat().st_size)
        again = Book(self.path)
        self.assertEqual((False, None), (again.on, again.find(key)))

    def test_other_things_that_are_not_saved_leave_it_alone(self):
        """开了没写进去、新配的没写进去、看过的时刻没记下来：没有人该被拦在外面，旧的那份不动。"""
        key = self.book.add("iPhone")
        with patch("src.kibo.phone.book.write_json", side_effect=OSError("满了")):
            self.book.put(on=True)
            with self.assertRaises(OSError):
                self.book.add("iPad")
            self.book.touch(self.book.phones[0].id)
        self.assertIsNotNone(Book(self.path).find(key))

    def test_a_deletion_that_was_not_saved_says_so_until_it_is(self):
        """删了、关了没写进盘，旧的那份也去不掉：现在马上不认，但下次打开软件旧的那份又会作数。要说得出来，还能再存一次。"""
        key = self.book.add("iPhone")
        self.book.put(on=True)
        self.assertEqual((), self.book.owed)
        with self.stuck():
            self.book.drop(self.book.phones[0].id)
            self.assertIsNone(self.book.find(key))
            self.assertEqual(("drop",), self.book.owed)
            self.book.put(on=False)
            self.assertEqual(("drop", "off"), self.book.owed)
            self.assertEqual(("drop", "off"), self.book.retry())
        self.assertIn(sha256(key.encode()).hexdigest(), self.path.read_text("utf-8"), "盘上还是旧的：这就是要说清楚的那一样")
        self.assertEqual((), self.book.retry())
        again = Book(self.path)
        self.assertEqual((False, None), (again.on, again.find(key)))

    def test_turning_it_off_again_writes_again(self):
        """上一回没存成的，再点一次同一个样子也要再写，不能当成没变。"""
        self.book.put(on=True)
        with patch("src.kibo.phone.book.write_json", side_effect=OSError("满了")):
            self.book.put(on=False)
        self.book.put(on=False)
        self.assertFalse(Book(self.path).on)

    def test_turned_on_but_not_saved(self):
        with patch("src.kibo.phone.book.write_json", side_effect=OSError("满了")):
            self.book.put(on=True)
            self.assertEqual(("on",), self.book.owed)
            self.book.put(on=False)
            self.assertEqual((), self.book.owed, "盘上本来就是关的，没有要说的")

    def test_any_later_save_settles_it(self):
        one, two = self.book.add("iPhone"), self.book.add("iPad")
        with patch("src.kibo.phone.book.write_json", side_effect=OSError("满了")):
            self.book.drop(self.book.find(one).id)
        self.book.touch(self.book.find(two).id)
        self.assertEqual((), self.book.owed)
        self.assertIsNone(Book(self.path).find(one))

    def test_a_read_only_file_does_not_keep_a_deleted_phone(self):
        """文件被设成了只读：不去掉这个记号，再试多少次都存不进去，删掉的手机重开以后又能连。"""
        key = self.book.add("iPhone")
        self.book.put(on=True)
        self.path.chmod(stat.S_IREAD)
        self.addCleanup(self.path.chmod, stat.S_IREAD | stat.S_IWRITE)
        self.assertTrue(self.book.drop(self.book.phones[0].id))
        self.book.put(on=False)
        self.assertEqual((), self.book.owed)
        again = Book(self.path)
        self.assertEqual((False, None), (again.on, again.find(key)))

    def test_cannot_be_read_means_nobody(self):
        key = self.book.add("iPhone")
        self.book.put(on=True)
        with patch.object(Path, "read_text", side_effect=PermissionError(13, "占着")):
            book = Book(self.path)
        self.assertEqual((False, ()), (book.on, book.phones))
        self.assertIsNone(book.find(key))
        self.assertEqual((), book.owed, "他什么都没点，没有要说的")
        with self.stuck():
            book.put(on=True)
            book.put(on=False)
        self.assertEqual(("off",), book.owed, "盘上是开是关不知道，照最坏的说")

    def test_one_damaged_row_means_nobody(self):
        """名单里有一行坏了，别的几行也信不过：一台都不认。"""
        key = self.book.add("iPhone")
        self.book.put(on=True)
        good = json.loads(self.path.read_text("utf-8"))
        for bad in (5, {"id": "a"}, {**good["phones"][0], "hash": "钥" * 64}, {**good["phones"][0], "hash": "short"}):
            with self.subTest(bad):
                self.path.write_text(json.dumps({**good, "phones": [*good["phones"], bad]}), "utf-8")
                book = Book(self.path)
                self.assertEqual((), book.phones)
                self.assertIsNone(book.find(key))

    def test_broken_file_means_nobody(self):
        self.path.parent.mkdir(parents=True)
        for broken in ("{", "[]", '{"on": 1, "phones": 3}', '{"on": true, "phones": [{"id": "a"}, 5]}', '{"phones": [{"id": "a", "name": "x", "hash": 5, "added": "", "seen": ""}]}'):
            with self.subTest(broken):
                self.path.write_text(broken, "utf-8")
                book = Book(self.path)
                self.assertEqual((), book.phones)
                self.assertIs(book.on, broken.startswith('{"on": true'))
        self.path.write_text("{", "utf-8")
        Book(self.path)
        self.assertTrue(list(self.path.parent.glob("kibo_phones.bad*")), "坏的那份留着")

    def test_when_it_was_last_seen(self):
        key = self.book.add("iPhone")
        one = self.book.find(key)
        self.assertFalse(self.book.watching(one.id))
        with patch("src.kibo.phone.book.write_json") as write:
            for _ in range(50):
                self.book.touch(one.id)
            self.assertLessEqual(write.call_count, 1, "一秒来两回，不能回回写盘")
        self.assertTrue(self.book.watching(one.id))
        self.assertTrue(self.book.phones[0].seen)


class Names(unittest.TestCase):
    def test_from_what_the_browser_says(self):
        for said, name in (("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)", "iPhone"), ("Mozilla/5.0 (iPad; CPU OS 16_0)", "iPad"),
                           ("Mozilla/5.0 (Linux; Android 14; 张三的手机) Chrome/120 Mobile", "安卓手机"), ("Mozilla/5.0 (Windows NT 10.0)", "电脑"),
                           ("<script>alert(1)</script>", "别的设备"), ("", "别的设备"), (None, "别的设备")):
            self.assertEqual(name, called(said))


class Pairs(unittest.TestCase):
    def setUp(self):
        self.clock, self.made = Clock(), []
        self.pairing = Pairing(self.make, clock=self.clock)

    def make(self, name):
        self.made.append(name)
        return f"key{len(self.made)}"

    def ask(self, address="192.168.1.20", name="iPhone"):
        return self.pairing.ask(name, address)

    def test_the_click_on_the_computer_decides(self):
        one = self.ask()
        self.assertRegex(one.code, r"^\d{6}$")
        self.assertEqual(("wait", ""), self.pairing.collect(one.ticket))
        self.assertEqual([one.code], [row.code for row in self.pairing.waiting()])
        self.assertEqual([], self.made, "没点头以前，钥匙都还没有")
        self.assertTrue(self.pairing.approve(one.id))
        self.assertEqual([], self.pairing.waiting())
        self.assertEqual(("yes", "key1"), self.pairing.collect(one.ticket))
        self.assertEqual(("old", ""), self.pairing.collect(one.ticket), "钥匙只给一次")

    def test_said_no(self):
        one = self.ask()
        self.assertTrue(self.pairing.refuse(one.id))
        self.assertEqual(("no", ""), self.pairing.collect(one.ticket))
        self.assertFalse(self.pairing.approve(one.id))
        self.assertEqual([], self.made)

    def test_a_minute_and_it_is_over(self):
        one = self.ask()
        self.clock.at += 59
        self.assertEqual(1, len(self.pairing.waiting()))
        self.clock.at += 2
        self.assertEqual([], self.pairing.waiting())
        self.assertFalse(self.pairing.approve(one.id), "过期了再点不算")
        self.assertEqual(("old", ""), self.pairing.collect(one.ticket))

    def test_nobody_came_for_the_key(self):
        """点了头，手机却走了：不留一台没人用的。"""
        one = self.ask()
        self.clock.at += 50
        self.pairing.approve(one.id)
        self.clock.at += 50
        self.assertEqual("yes", self.pairing.collect(one.ticket)[0], "点头以后再给一分钟")
        two = self.ask()
        self.pairing.approve(two.id)
        self.clock.at += 61
        self.assertEqual(("old", ""), self.pairing.collect(two.ticket))
        self.assertEqual(1, len(self.made))

    def test_five_times_then_a_rest(self):
        for _ in range(5):
            one = self.ask()
            self.pairing.refuse(one.id)
        with self.assertRaises(Resting) as rest:
            self.ask()
        self.assertTrue(0 < rest.exception.left <= 300)
        self.assertGreater(self.pairing.resting(), 0)
        self.clock.at += 299
        with self.assertRaises(Resting):
            self.ask("192.168.1.99")
        self.clock.at += 2
        self.assertEqual(0, self.pairing.resting())
        self.ask()

    def test_the_fifth_one_still_counts(self):
        for _ in range(4):
            self.pairing.refuse(self.ask().id)
        one = self.ask()
        self.assertTrue(self.pairing.approve(one.id))
        self.assertEqual("yes", self.pairing.collect(one.ticket)[0])
        for _ in range(5):
            self.pairing.refuse(self.ask().id)

    def test_same_phone_again_replaces_the_old_number(self):
        one, two = self.ask(), self.ask()
        self.assertEqual([two.id], [row.id for row in self.pairing.waiting()])
        self.assertFalse(self.pairing.approve(one.id))
        self.assertEqual("old", self.pairing.collect(one.ticket)[0])

    def test_three_at_once(self):
        rows = [self.ask(f"192.168.1.{n}") for n in (20, 21, 22)]
        self.assertEqual(3, len({row.code for row in rows}))
        with self.assertRaises(Full):
            self.ask("192.168.1.23")
        self.pairing.refuse(rows[0].id)
        self.ask("192.168.1.23")

    def test_no_two_numbers_alike(self):
        with patch("src.kibo.phone.book.secrets.randbelow", side_effect=[7, 7, 7, 8]):
            self.assertEqual(["000007", "000008"], [self.ask("192.168.1.20").code, self.ask("192.168.1.21").code])

    def test_wrong_tickets(self):
        one = self.ask()
        for bad in ("", "x", one.code, one.id, None, 5, one.ticket[:-1]):
            self.assertEqual(("old", ""), self.pairing.collect(bad))

    def test_turning_it_off_forgets(self):
        one = self.ask()
        for _ in range(4):
            self.ask()
        self.pairing.clear()
        self.assertEqual(([], 0), (self.pairing.waiting(), self.pairing.resting()))
        self.assertEqual("old", self.pairing.collect(one.ticket)[0])
        self.ask()

    def test_could_not_write_it_down(self):
        one = self.ask()
        self.pairing.approve(one.id)
        self.pairing.make = lambda name: (_ for _ in ()).throw(OSError("满了"))
        self.assertEqual(("bad", ""), self.pairing.collect(one.ticket))

    def test_ticket_is_not_shown_anywhere(self):
        one = self.ask()
        self.assertNotIn(one.ticket, repr(one))


class Written(unittest.TestCase):
    def test_file_says_nothing_private(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "p.json"
            book = Book(path)
            book.add(called("Mozilla/5.0 (Linux; Android 14; 张三的手机)"))
            self.assertNotIn("张三", path.read_text("utf-8"))
            self.assertEqual({"version", "on", "port", "address", "phones"}, set(json.loads(path.read_text("utf-8"))))


if __name__ == "__main__":
    unittest.main()
