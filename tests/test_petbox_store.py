"""本机清单（petbox.store）和认同一只（petbox.identity）：存取、用户改过的不被盖掉、换格子、长得一样、别动不丢。"""
import csv
import json
import tempfile
import unittest
from pathlib import Path

from src.kibo.home.read import TEAMS, UNSURE
from src.kibo.petbox import identity
from src.kibo.petbox import store as module
from src.kibo.petbox.store import Store, StoreError

try:
    from .test_petbox_kit import GRID, NOW, PLAIN, anyone, facts, fill, open_store, pet, rng, sight
except ImportError:
    from test_petbox_kit import GRID, NOW, PLAIN, anyone, facts, fill, open_store, pet, rng, sight

DAY = 86400


class Disk(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = self.root / "petbox" / "petbox.sqlite"

    def test_everything_is_still_there_after_reopening(self):
        first = open_store(self, path=self.path)
        fill(first, sight(2, 7, nickname="团团", factors=[72, 71]), sight(2, 8, special=1, sure=.95))
        pid = first.pets()[0].id
        first.correct(pid, "grade", 7)
        first.pin(pid)
        first.close()
        again = open_store(self, path=self.path)
        pet, other = again.pets()
        self.assertEqual((pid, 2, 7, "第 2 屋第 7 格"), (pet.id, pet.box, pet.slot, pet.where))
        self.assertEqual(("团团", [71, 72], 7, True), (pet.known("nickname"), pet.known("factors"), pet.known("grade"), pet.pinned))
        self.assertEqual((2, .99, NOW, True), (pet.cell("grade").read, pet.cell("grade").sure, pet.cell("grade").at, pet.cell("grade").by_user))
        self.assertEqual((1, .95, False), (other.known("special"), other.cell("special").sure, other.cell("special").by_user))
        snap = again.snapshot()
        self.assertEqual((2, 2, 0), (len(snap.pets), snap.shown, snap.released))

    def test_a_damaged_file_is_reported_and_left_alone(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"not a database at all" * 100)
        before = self.path.read_bytes()
        with self.assertRaisesRegex(StoreError, "打不开"):
            Store(self.path, facts())
        self.assertEqual(before, self.path.read_bytes())

    def test_a_newer_format_is_left_alone(self):
        box = open_store(self, path=self.path)
        box.db.execute("PRAGMA user_version = 99")
        box.close()
        with self.assertRaisesRegex(StoreError, "更新的版本"):
            Store(self.path, facts())

    def test_export_for_people_and_for_programs(self):
        box = open_store(self, path=self.path)
        fill(box, sight(1, 1, factors=[71], nickname="团团"), sight(1, 2, special=2, grade=9), sight(1, 3, species=(12)))
        box.correct(box.pets()[0].id, "level", 33)
        table = self.root / "清单.csv"
        box.export(table)
        self.assertTrue(table.read_bytes().startswith(b"\xef\xbb\xbf"))      # Excel 靠这个认中文
        with table.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual(["石一", "石一", "石二"], [r["物种"] for r in rows])
        self.assertEqual(("团团", "33 级", "等级", "硬壳", "搬石头 22（最高 30）"),
                         (rows[0]["自己起的名字"], rows[0]["等级"], rows[0]["你改过的"], rows[0]["因子"], rows[0]["工种评分"]))
        self.assertEqual(("闪光", "SSS"), (rows[1]["特殊类型"], rows[1]["评分"]))
        full = self.root / "清单.json"
        box.export(full)
        saved = json.loads(full.read_text(encoding="utf-8"))
        self.assertEqual(3, saved["总数"])
        self.assertEqual({"读到": 10, "把握": .99, "你改成": 33}, saved["奇波"][0]["各项"]["level"])

    def test_wiping_really_removes_it_but_not_todays_count(self):
        """清空一次不能换来又放 20 只。"""
        box = open_store(self, path=self.path)
        fill(box, sight(1, 1, nickname="绝无仅有的名字"))
        self.assertTrue(box.book("一次性", "清单", range(1, 6), 20))
        box.save_settings({"same": {"on": True, "keep": 9}})
        box.wipe()
        self.assertEqual(((), None, 5), (box.snapshot().pets, box.snapshot().shown, box.snapshot().released))
        self.assertEqual({"same": {"on": True, "keep": 9}}, box.settings())
        self.assertEqual(5, box.released_today())
        box.close()
        self.assertNotIn("绝无仅有的名字".encode(), self.path.read_bytes())

    def test_nothing_is_created_until_someone_opens_the_list(self):
        self.assertTrue(str(module.PATH).replace("\\", "/").endswith("user_data/petbox/petbox.sqlite"))
        self.assertFalse(self.path.parent.exists())


class EditTests(unittest.TestCase):
    def setUp(self):
        self.box = open_store(self)
        fill(self.box, sight(1, 1))
        self.pid = self.box.pets()[0].id

    def pet(self):
        return self.box.pet(self.pid)

    def test_reading_again_never_overwrites_what_the_user_fixed(self):
        self.box.correct(self.pid, "grade", 8)
        for grade in (2, 3, 1):
            fill(self.box, sight(1, 1, grade=grade))
            cell = self.pet().cell("grade")
            self.assertEqual((8, True, grade), (cell.value, cell.by_user, cell.read))
        self.box.undo(self.pid, "grade")
        self.assertEqual((1, False), (self.pet().known("grade"), self.pet().cell("grade").by_user))

    def test_a_misread_the_user_fixed_does_not_become_a_stranger(self):
        """物种读错了、用户改对了：下次软件照样读错，也还是同一只。"""
        self.box.correct(self.pid, "species", 21)
        for wrong_again_or_right in (11, 21):
            fill(self.box, sight(1, 1, species=wrong_again_or_right))
            self.assertEqual([(self.pid, 21)], [(p.id, p.known("species")) for p in self.box.pets()])

    def test_an_unclear_look_lowers_trust_but_keeps_the_last_good_value(self):
        fill(self.box, sight(1, 1, sure=.4, only=(), special=1), sight(1, 2))
        cell = self.pet().cell("special")
        self.assertEqual((0, .4, None), (cell.read, cell.sure, self.pet().known("special")))
        fill(self.box, sight(1, 1), sight(1, 2))
        self.assertEqual(0, self.pet().known("special"))

    def test_could_not_read_is_different_from_did_not_look(self):
        self.box.take({1: [module.Sight(1, 1, {"species": (11, .99), "grade": (None, 0.)})]}, 1)
        self.assertIsNone(self.pet().known("grade"))
        self.assertEqual([81], self.pet().known("factors"))       # 这次没去看因子，上次看清的还在

    def test_bad_input_is_refused_and_changes_nothing(self):
        for name, value in (("grade", 0), ("grade", 10), ("grade", True), ("level", "10"), ("special", 6), ("factors", [71, 71]),
                            ("potentials", [1, 2, 3]), ("labour", [[1, 50, 40]]), ("duty", "睡觉"), ("locked", 1),
                            ("nickname", None), ("没有这一项", 1), ("pinned", True)):
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                self.box.correct(self.pid, name, value)
        for sure in (-.1, 1.1, float("nan"), None):
            with self.subTest(sure=sure), self.assertRaises(ValueError):
                fill(self.box, sight(1, 1, sure=sure, only=("species",)))
        with self.assertRaisesRegex(ValueError, "同一格"):
            fill(self.box, sight(1, 1), sight(1, 1))
        with self.assertRaises(ValueError):
            self.box.take({2: [sight(1, 1)]}, 1)                    # 写着第 2 屋，里面却是第 1 屋的
        with self.assertRaisesRegex(ValueError, "总数"):
            self.box.take({1: [sight(1, 1)]}, "1")
        with self.assertRaises(KeyError):
            self.box.correct(999, "grade", 3)
        self.assertEqual(PLAIN, {name: self.pet().known(name) for name in PLAIN})

    def test_details_go_to_the_one_on_that_spot(self):
        box = open_store(self)
        fill(box, sight(1, 1, only=GRID), sight(1, 2, only=GRID, level=30))
        # 点开细节以前，因子是「没看过」
        self.assertIsNone(box.pets()[1].known("factors"))
        pid = box.detail(1, 2, {"level": (30, .99), "factors": ([72, 71], .99)})
        self.assertEqual((box.pets()[1].id, [71, 72]), (pid, box.pets()[1].known("factors")))
        self.assertIsNone(box.detail(1, 2, {"level": (12, .99), "factors": ([81], .99)}))   # 等级倒退：这格已经不是它了
        self.assertEqual([71, 72], box.pets()[1].known("factors"))
        self.assertIsNone(box.detail(5, 5, {"level": (12, .99)}))

    def test_something_seen_elsewhere(self):
        """家园名单上看到的「在做什么」：按格子记上，时刻写的是看家园那时候，更新的、用户改过的不盖掉。"""
        box = open_store(self)
        fill(box, *(sight(1, n, only=set(PLAIN) - {"duty"}) for n in (1, 2, 3)), sight(2, 1))
        pids = {(p.box, p.slot): p.id for p in box.pets()}
        box.correct(pids[1, 2], "duty", "show")
        found = {(1, 1): ("wheel", .95), (1, 2): ("idle", .95), (2, 1): ("team", .95), (9, 9): ("idle", .95)}
        self.assertEqual(2, box.lend("duty", found, NOW - 3600))
        cells = {(p.box, p.slot): p.cell("duty") for p in box.pets()}
        self.assertEqual(("wheel", .95, NOW - 3600), (cells[1, 1].read, cells[1, 1].sure, cells[1, 1].at))
        self.assertEqual(("show", "idle"), (cells[1, 2].value, cells[1, 2].read))
        self.assertEqual((None, "idle"), (cells[1, 3].value, cells[2, 1].value))          # 没看到的不写；手上的更新，不用旧的盖
        with self.assertRaises(ValueError):
            box.lend("duty", {(1, 1): ("睡觉", .95)}, NOW)

    def test_the_ledger_guards_the_limit_by_itself(self):
        """就算前面的检查漏了，记账这一层也不会让名额超、让同一张确认用两次。"""
        self.assertTrue(self.box.book("甲", "清单", range(15), 20))
        self.assertFalse(self.box.book("乙", "清单", range(6), 20))
        self.assertFalse(self.box.book("甲", "清单", range(1), 20))
        self.assertTrue(self.box.book("丙", "清单", range(5), 20))
        self.assertFalse(self.box.book(None, "清单", (), 20))
        self.assertEqual((20, True, False), (self.box.released_today(), self.box.used("甲"), self.box.used("乙")))

    def test_settings_are_kept_with_the_list(self):
        self.assertIsNone(self.box.settings())
        self.box.save_settings({"daily": 5})
        self.assertEqual({"daily": 5}, self.box.settings())


class DutyTests(unittest.TestCase):
    """在做什么：奇波小屋里看不出来，家园「劳作管理」的名单上挂着牌子，格子和仓库一样排。"""

    def ask(self, seats, *pets):
        return identity.duties(pets, seats)

    def test_the_tag_says_what_it_is_doing(self):
        words = {"": "idle", "骑乘小队": "wheel", "战斗小队": "team", "解谜小队": "puzzle", "放牧中": "home", "派驻中": "home", "展示中": "show"}
        self.assertEqual(set(TEAMS), set(words) - {""})
        got = self.ask({(1, n): (11, busy) for n, busy in enumerate(words, 1)}, *(pet(n) for n in range(1, 9)))
        self.assertEqual({(1, n): (duty, .95) for n, duty in enumerate(words.values(), 1)}, got)
        for unclear in ("在别的队伍里", UNSURE):                                      # 有牌子、没认出是哪块；连有没有都没看清：不许说闲着
            self.assertEqual({(1, 1): (None, 0.)}, self.ask({(1, 1): (11, unclear)}, pet(1)))
        self.assertEqual({(1, 1): ("home", .95)}, self.ask({(1, 1): (None, "派驻中")}, pet(1)))      # 名单上没认出是哪种的，牌子照样算

    def test_an_unclear_tag_takes_back_the_old_word(self):
        """上回记着闲着，这回牌子没看清：不能还当它闲着，放生清单就是照这个挑的。"""
        box = open_store(self)
        fill(box, *(sight(1, n, only=set(PLAIN) - {"duty"}) for n in (1, 2)), at=NOW - 7200)
        for at, second, duties in ((NOW - 3600, "", ["idle", "idle"]), (NOW - 60, UNSURE, ["idle", None])):
            box.lend("duty", identity.duties(box.pets(), {(1, 1): (11, ""), (1, 2): (11, second)}), at)
            self.assertEqual(duties, [p.known("duty") for p in box.pets()])

    def test_a_house_that_was_rearranged_is_left_out(self):
        """看家园以后挪过奇波：哪一间有一只对不上，那一间就都不信，别的间照旧。"""
        two = [pet(1), pet(2, species=21), pet(3, box=2, slot=1), pet(4, box=2, slot=2, species=21)]
        for moved in ({(2, 1): (21, ""), (2, 2): (21, "")}, {(2, 1): (11, ""), (2, 9): (21, "")}):         # 换了一只；那一格现在是空的
            self.assertEqual({(1, 1): ("idle", .95), (1, 2): ("idle", .95)}, self.ask({(1, 1): (11, ""), (1, 2): (21, "")} | moved, *two))
        blurred = pet(4, box=2, slot=2, blank=("species",))
        self.assertEqual({(2, 1), (2, 2)}, set(self.ask({(2, 1): (11, ""), (2, 2): (21, "")}, two[2], blurred)))        # 没认出是哪种的，不算对不上


class SameOneTests(unittest.TestCase):
    """重复读：什么时候算同一只。"""

    def setUp(self):
        self.box = open_store(self)

    def ids(self):
        return {(p.box, p.slot): p.id for p in self.box.pets()}

    def test_same_spot_same_one(self):
        fill(self.box, sight(1, 1), sight(1, 2, species=21))
        before = self.ids()
        report = fill(self.box, sight(1, 1, level=14, grade=3), sight(1, 2, species=21))
        self.assertEqual((before, 2, 0, 0), (self.ids(), len(report.same), len(report.new), len(report.gone)))

    def test_growing_up_is_still_the_same_one(self):
        """长大以后评分字母换了一把尺子，变低也还是它；练过、喂过因子果也还是它。"""
        fill(self.box, sight(1, 1))
        before = self.ids()
        fill(self.box, sight(1, 1, species=12, level=25, grade=1))
        fill(self.box, sight(1, 1, species=12, level=25, grade=3, aptitude=2, potentials=[4, 3, 3, 3, 3, 3], factors=[71, 81]))
        self.assertEqual(before, self.ids())

    def test_different_one_on_the_spot(self):
        for change in ({"level": 9}, {"species": 21}, {"special": 1}, {"hobby": 2}, {"potentials": [3, 3, 3, 3, 3, 2]}, {"factors": [71]},
                       {"grade": 1}):
            with self.subTest(change=change):
                box = open_store(self)
                fill(box, sight(1, 1))
                old = box.pets()[0].id
                report = fill(box, sight(1, 1, **change))
                self.assertEqual(([old], 1), (report.gone, len(report.new)))
                self.assertNotEqual(old, box.pets()[0].id)

    def test_moved_with_the_same_details(self):
        fill(self.box, sight(1, 1, potentials=[1, 2, 3, 4, 5, 6]), sight(1, 2), sight(2, 1, species=21))
        before = self.ids()
        report = fill(self.box, sight(1, 1, species=21), sight(1, 2), sight(3, 5, potentials=[1, 2, 3, 4, 5, 6]))
        self.assertEqual({(3, 5): before[1, 1], (1, 2): before[1, 2], (1, 1): before[2, 1]}, self.ids())
        self.assertEqual(({before[1, 1], before[2, 1]}, [], []), (set(report.moved), report.new, report.gone))

    def test_moved_but_only_the_grid_was_read(self):
        """换了格子、又没看细节：当成它，但旧的细节不敢沿用。"""
        fill(self.box, sight(1, 1), sight(1, 2, species=21))
        pid = self.ids()[1, 1]
        fill(self.box, sight(1, 2, species=21, only=GRID), sight(1, 9, only=GRID))
        pet = self.box.pet(pid)
        self.assertEqual((1, 9, 11, None), (pet.box, pet.slot, pet.known("species"), pet.known("factors")))

    def test_a_pinned_one_that_moved_is_found_again_by_its_details(self):
        """标了别动、细节也看过的换了格子：只看格子时先算没找到，点开细节对上了再认回来，不拿长得像的凑数。"""
        fill(self.box, sight(1, 1, factors=[71]), sight(1, 2, species=21))
        pid = self.ids()[1, 1]
        self.box.pin(pid)
        fill(self.box, sight(1, 2, species=21, only=GRID), sight(1, 8, only=GRID), sight(1, 9, only=GRID))
        self.assertEqual([pid], [p.id for p in self.box.snapshot().lost])
        report = fill(self.box, sight(1, 2, species=21), sight(1, 8), sight(1, 9, factors=[71]))
        self.assertEqual(([], []), (report.gone, report.new))
        self.assertEqual(((), 1, 9, True), (self.box.snapshot().lost, self.box.pet(pid).box, self.box.pet(pid).slot, self.box.pet(pid).pinned))
        self.assertEqual(1, sum(p.pinned for p in self.box.pets()))
        self.assertEqual(3, len(self.box.pets()))

    def test_opening_the_details_finds_it_too(self):
        fill(self.box, sight(1, 1, factors=[71]), sight(1, 2, species=21))
        pid = self.ids()[1, 1]
        self.box.pin(pid)
        fill(self.box, sight(1, 2, species=21, only=GRID), sight(1, 8, only=GRID), sight(1, 9, only=GRID))
        details = {name: (PLAIN[name], .99) for name in PLAIN if name not in GRID}
        self.assertNotEqual(pid, self.box.detail(1, 8, details))
        self.assertEqual(pid, self.box.detail(1, 9, details | {"factors": ([71], .99)}))
        self.assertEqual((3, (), 9, True), (len(self.box.pets()), self.box.snapshot().lost, self.box.pet(pid).slot, self.box.pet(pid).pinned))

    def test_a_pinned_one_without_details_keeps_its_pin_when_it_moves(self):
        fill(self.box, sight(1, 1, only=GRID), sight(1, 2, species=21))
        pid = self.ids()[1, 1]
        self.box.pin(pid)
        fill(self.box, sight(1, 2, species=21, only=GRID), sight(1, 9, only=GRID))
        self.assertEqual((9, True, ""), (self.box.pet(pid).slot, self.box.pet(pid).pinned, self.box.pet(pid).doubt))

    def test_an_edited_one_that_moved_asks_the_user(self):
        fill(self.box, sight(1, 1, only=GRID), sight(1, 2, species=21))
        pid = self.ids()[1, 1]
        self.box.correct(pid, "grade", 6)
        fill(self.box, sight(1, 2, species=21, only=GRID), sight(1, 9, only=GRID))
        pet = self.box.pet(pid)
        self.assertEqual(6, pet.known("grade"))
        self.assertIn("请看一眼", pet.doubt)
        self.box.settle(pid)
        self.assertEqual("", self.box.pet(pid).doubt)

    def test_twins_in_a_reshuffled_box_all_keep_the_pin(self):
        """三只长得一样、都没看过细节，标了其中一只别动，重新排过以后分不清了：三只都按别动。"""
        fill(self.box, *(sight(1, n, only=GRID) for n in (1, 2, 3)), sight(1, 4, species=21))
        self.box.pin(self.ids()[1, 2])
        fill(self.box, *(sight(1, n, only=GRID) for n in (2, 3, 4)), sight(1, 1, species=21, only=GRID))
        twins = [p for p in self.box.pets() if p.known("species") == 11]
        self.assertEqual([True] * 3, [p.pinned for p in twins])
        self.assertTrue(all("长得一样" in p.doubt and p.known("factors") is None for p in twins))
        self.assertFalse(next(p for p in self.box.pets() if p.known("species") == 21).pinned)

    def test_the_pin_only_spreads_to_those_it_could_be(self):
        """等级比它低的、评分比它差的，不可能是它：不跟着标，也不来烦用户。"""
        fill(self.box, sight(1, 1, only=GRID, level=20, grade=3), sight(1, 2, only=GRID), sight(1, 3, only=GRID, level=30, grade=2),
             sight(1, 4, species=21))
        self.box.pin(self.ids()[1, 1])
        fill(self.box, sight(1, 1, species=21), sight(1, 2, only=GRID), sight(1, 3, only=GRID, level=30, grade=2),
             sight(1, 4, only=GRID, level=20, grade=3))
        self.assertEqual([4], [p.slot for p in self.box.pets() if p.pinned or p.doubt])

    def test_a_big_crowd_is_not_marked_wholesale(self):
        """刷群落会攒下一大堆同种的：标了的那只混进去认不出来，提醒一次就好，不把几十只全标上。"""
        fill(self.box, *(sight(1, n, only=GRID) for n in range(1, 21)), sight(1, 21, species=21))
        pid = self.ids()[1, 5]
        self.box.pin(pid)
        report = fill(self.box, sight(1, 1, species=21), *(sight(1, n, only=GRID) for n in range(2, 22)))
        self.assertEqual(([pid], [], [pid]), ([p.id for p in self.box.snapshot().lost], [p for p in self.box.pets() if p.pinned], report.gone))

    def test_twins_nobody_marked_do_not_bother_the_user(self):
        fill(self.box, sight(1, 1), sight(1, 2, factors=[71]), sight(1, 3, species=21))
        fill(self.box, sight(1, 1, species=21, only=GRID), sight(1, 2, only=GRID), sight(1, 3, only=GRID))
        twins = [p for p in self.box.pets() if p.known("species") == 11]
        self.assertEqual([("", None)] * 2, [(p.doubt, p.known("factors")) for p in twins])

    def test_one_released_and_the_rest_closed_up(self):
        """第 1 格的放掉了，后面的往前补：不能把第 1 格的细节安到补上来的那只头上。"""
        fill(self.box, sight(1, 1, factors=[81]), sight(1, 2, factors=[71, 72]), sight(1, 3, species=21))
        fill(self.box, sight(1, 1, only=GRID), sight(1, 2, species=21, only=GRID))
        first = next(p for p in self.box.pets() if p.known("species") == 11)
        self.assertIsNone(first.known("factors"))

    def test_only_the_boxes_that_were_read_change(self):
        fill(self.box, sight(1, 1), sight(2, 1, species=21))
        before = self.ids()
        report = self.box.take({1: []}, 1)
        self.assertEqual([before[1, 1]], report.gone)
        self.assertEqual({(2, 1): before[2, 1]}, self.ids())

    def test_a_pinned_one_that_disappears_is_remembered(self):
        fill(self.box, sight(1, 1), sight(1, 2, species=21))
        pid = self.ids()[1, 1]
        self.box.pin(pid)
        fill(self.box, sight(1, 2, species=21))
        self.assertEqual([pid], [p.id for p in self.box.snapshot().lost])
        with self.assertRaises(ValueError):
            self.box.forget(self.ids()[1, 2])                     # 还在的不能「不用找了」
        self.box.forget(pid)
        self.assertEqual((), self.box.snapshot().lost)

    def test_report_says_it_in_words(self):
        first = fill(self.box, sight(1, 1), sight(1, 2, species=21))
        self.assertEqual("一共 2 只，都是头一次记下。", first.text)      # 没有上一次，说「认出 0 只」像是一只都没看懂
        report = fill(self.box, sight(1, 1), sight(1, 3, species=22), total=3)
        self.assertEqual("一共 2 只：和上次对得上 1 只，新来 1 只，没找到 1 只。游戏里显示 3 只，对不上，要重新读。", report.text)


class RareTests(unittest.TestCase):
    """特殊的有几只、各是哪种，一句话。看仓库的回话、AI 工具、仓库那一页说的是同一句。"""

    def said(self, *kinds):
        """None 是没认过；写成负数的是把握不够，认准了是这一种，可能还带别的。"""
        return module.rare([pet(n, blank=("special",)) if kind is None else pet(n, special=abs(kind), sure=.5 if kind < 0 else .97) for n, kind in enumerate(kinds, 1)])

    def test_says_how_many_of_each(self):
        self.assertEqual("特殊的 5 只：异色 2、闪光 1、闪光异色 1、闪光星彩 1", self.said(0, 5, 1, 0, 3, 2, 1))
        self.assertEqual("特殊的 0 只", self.said(0, 0))
        self.assertEqual("特殊的 0 只", self.said())

    def test_never_looked_is_not_none(self):
        self.assertEqual("是不是特殊的还没认过", self.said(None, None))
        self.assertEqual("还没认出特殊的，有 2 只没认过", self.said(None, 0, None))
        self.assertEqual("特殊的认出 1 只：闪光 1，还有 2 只没认过", self.said(None, 2, None, 0))

    def test_half_known_ones_count_too(self):
        """异色的单子看到了、闪光的没看全：它一定是特殊的，只是说不准还闪不闪光。"""
        self.assertEqual("特殊的 3 只：异色 2、闪光 1（其中 2 只可能不止这一种）", self.said(-1, 2, -1, 0))
        self.assertEqual("特殊的认出 1 只：星彩 1（其中 1 只可能不止这一种），还有 1 只没认过", self.said(-4, None))

    def test_what_the_user_said_counts(self):
        box = open_store(self)
        fill(box, sight(1, 1, special=0))
        box.correct(box.pets()[0].id, "special", 4)
        self.assertEqual("特殊的 1 只：星彩 1", module.rare(box.pets()))


class SimulationTests(unittest.TestCase):
    """真身已知的随机推演：打乱、搬家、放走、新来，再读一遍，看清单认得对不对。"""
    BOXES = (1, 2, 3)

    def creature(self, dice, alike):
        one = anyone(dice, (11, 12, 21, 22, 100))
        if alike:                      # 只看格子的话，大多数长得一模一样
            one |= {"species": dice.choice((11, 21)), "special": 0, "level": dice.choice((5, 6)), "grade": 2, "aptitude": 1,
                    "locked": False, "duty": "idle", "hobby": 1}
        return one

    def world(self, dice, alike):
        places = dice.sample([(box, slot) for box in self.BOXES for slot in range(1, 11)], 20)
        return {place: self.creature(dice, alike) | {"true": n} for n, place in enumerate(places)}

    def change(self, dice, world, fresh, alike):
        def empty():
            return [(b, s) for b in self.BOXES for s in range(1, 11) if (b, s) not in world]
        for place in dice.sample(sorted(world), dice.randint(0, 3)):         # 放走几只
            del world[place]
        for place in dice.sample(sorted(world), dice.randint(0, 3)):         # 搬去别的格子
            world[dice.choice(empty())] = world.pop(place)
        for box in self.BOXES:                                               # 有的屋重新排过
            if dice.random() < .4:
                moved = [world.pop(p) for p in sorted(world) if p[0] == box]
                dice.shuffle(moved)
                world.update({(box, n): one for n, one in enumerate(moved, 1)})
        for one in world.values():                                           # 有的升了级、长大了
            if dice.random() < .2:
                one["level"] += dice.randint(1, 5)
                one["species"] = 12 if one["species"] == 11 and dice.random() < .5 else one["species"]
        for place in dice.sample(empty(), dice.randint(0, 3)):               # 新抓几只
            world[place] = self.creature(dice, alike) | {"true": next(fresh)}

    def read(self, dice, box, world, only=None, blurry=0.):
        found = {n: [] for n in self.BOXES}
        for (house, slot), one in world.items():
            cells = {k: (v, .3 if dice.random() < blurry else .99) for k, v in one.items() if k != "true" and (only is None or k in only)}
            found[house].append(module.Sight(house, slot, cells))
        return box.take(found, len(world))

    def test_with_full_details_everyone_is_recognised(self):
        for seed in range(80):
            dice, box, fresh = rng(seed), open_store(self), iter(range(1000, 2000))
            world = self.world(dice, seed % 2)
            self.read(dice, box, world)
            who = {p.id: world[p.box, p.slot]["true"] for p in box.pets()}
            self.change(dice, world, fresh, seed % 2)
            report = self.read(dice, box, world)
            now = {p.id: world[p.box, p.slot]["true"] for p in box.pets()}
            with self.subTest(seed=seed):
                self.assertEqual({pid: true for pid, true in who.items() if true in now.values()},
                                 {pid: true for pid, true in now.items() if true < 1000})       # 没有张冠李戴，也没有认丢
                self.assertEqual({true for true in now.values() if true >= 1000}, {now[pid] for pid in report.new})
                self.assertEqual(set(who) - set(now), set(report.gone))

    def test_a_pin_never_silently_falls_off(self):
        """标了别动的，要么还标着，要么被记成「没找到」（那时一只都不许放）。

        唯一的例外是原地顶替：一只正好补在另一只看不出差别的那一格，画面上不留痕迹。这种由规则那一层再拦一道。"""
        swaps = checked = 0
        for seed in range(400):
            dice, box, fresh = rng(seed), open_store(self), iter(range(1000, 2000))
            world = self.world(dice, True)
            self.read(dice, box, world, dice.choice((None, GRID)))
            spots = {p.id: (p.box, p.slot) for p in box.pets()}
            marked = dice.sample(sorted(spots), 4)
            for pid in marked:
                box.pin(pid)
            truth = {world[spots[pid]]["true"]: pid for pid in marked}
            self.change(dice, world, fresh, True)
            self.read(dice, box, world, dice.choice((None, GRID)), dice.choice((0., .15)))
            now = {(p.box, p.slot): p for p in box.pets()}
            lost = box.snapshot().lost
            for place, one in world.items():
                if one["true"] not in truth or lost:
                    continue
                checked += 1
                if not now[place].pinned:
                    mark = box.pet(truth[one["true"]])
                    self.assertTrue(mark.pinned)
                    self.assertTrue(spots[mark.id] == (mark.box, mark.slot) or spots.get(now[place].id) == place, f"第 {seed} 轮：别动丢了")
                    swaps += 1
        self.assertGreater(checked, 200)
        self.assertLess(swaps, checked * .05)


if __name__ == "__main__":
    unittest.main()
