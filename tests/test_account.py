"""换游戏号：认号、整批挪文件、断在中间接着挪、接回以前的号。号都是编的，文件都在临时文件夹里。"""
from concurrent.futures import Future
from contextlib import suppress
from datetime import datetime, timedelta
import json
import logging
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np

from src.kibo import account, scan_range
from src.kibo.kibo_marks import KiboMarks, is_confirmed
from src.kibo.records import BEIJING, RecordBook

BIG, SMALL, THIRD = "10000000001", "20000000002", "30000000003"      # 编的
NOW = datetime(2026, 12, 22, 21, 0, tzinfo=BEIJING)
DAY = "2026-12-22"
ALL, FEW = account.MINE, frozenset(("kibo_marks.json", "kibo_records.jsonl", "eggs.json", "swept"))


def tree(root) -> dict:
    """文件夹里有什么、内容是什么，用来比「一字不差」。"""
    root = Path(root)
    return {path.relative_to(root).as_posix(): path.read_bytes() for path in sorted(root.rglob("*")) if path.is_file()}


class Case(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "user_data"
        self.root.mkdir()
        self.now = NOW
        for patch in (mock.patch.object(account, "COST", 2), mock.patch.object(account, "_now", lambda: self.now),       # 算编号故意很慢，等着落盘也慢，测试里不用
                      mock.patch.object(account.os, "fsync")):
            patch.start()
            self.addCleanup(patch.stop)
        self.book = account.Accounts(self.root)

    def put(self, name, text="", root=None):
        path = Path(root or self.root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def fill(self, word, root=None):
        """一个号该有的东西各放一样。"""
        for name in account.MINE:
            self.put(name if "." in name else f"{name}/{word}.json", f"{name} {word}", root)
        self.put(f"home_read/{word}.png", word, root)

    def mine(self):
        """现在这个号的东西。accounts 和属于电脑的不算。"""
        return {name: data for name, data in tree(self.root).items() if account.belongs(name.split("/")[0])}

    def come(self, uid):
        """认准了是这个号。"""
        return self.book.turn(self.book.id_of(uid))


class IdTest(Case):
    def test_same_number_same_folder_and_the_number_itself_is_never_written(self):
        self.fill("大")
        with self.assertNoLogs(level=logging.DEBUG):
            self.come(BIG)
            self.come(SMALL)
        self.assertEqual(self.book.id_of(BIG), account.Accounts(self.root).id_of(BIG))       # 重开软件还是同一个
        self.assertNotEqual(self.book.id_of(BIG), self.book.id_of(SMALL))
        everything = "\n".join([*tree(self.root), *(data.decode("utf-8", "replace") for data in tree(self.root).values())])
        for number in (BIG, SMALL):
            self.assertNotIn(number, everything)

    def test_every_computer_has_its_own_salt(self):
        with tempfile.TemporaryDirectory() as other:
            self.assertNotEqual(self.book.id_of(BIG), account.Accounts(other).id_of(BIG))

    def test_salt_is_kept_before_it_is_used(self):
        """先算了编号、还没登记就断电的话，下次算出来要还是同一个。"""
        first = self.book.id_of(BIG)
        self.assertEqual(account.Accounts(self.root).id_of(BIG), first)

    def test_real_cost_is_slow_enough(self):
        mock.patch.stopall()
        self.addCleanup(mock.patch.stopall)
        self.assertGreaterEqual(account.COST, 2 ** 14)       # 11 位数字太短，算得快就能一个个试出来

    def test_a_broken_index_that_cannot_be_put_aside_is_not_a_crash(self):
        """首页、发现页一打开就要问它，出什么错都不能让窗口打不开。"""
        self.put("index.json", "{坏了", self.root / "accounts")
        with mock.patch.object(account.os, "replace", side_effect=PermissionError(13, "占着")), self.assertLogs("src.kibo.account", logging.WARNING):
            self.assertEqual("", account.Accounts(self.root).now)

    def test_broken_index_is_kept_aside_and_the_folders_can_be_claimed_again(self):
        self.fill("大")
        self.come(BIG)
        self.come(SMALL)
        self.fill("小")
        (self.root / "accounts/index.json").write_text("{坏了", encoding="utf-8")
        with self.assertLogs("src.kibo.account", logging.WARNING):
            book = account.Accounts(self.root)
        self.assertEqual("", book.now)
        book.turn(book.id_of(SMALL))
        self.assertEqual(2, len(book.known))
        self.assertTrue(book.known[0]["until"])              # 大号那一份没丢，设置页里还能接回来
        self.assertTrue(list((self.root / "accounts").glob("index.bad*")))


class SwapTest(Case):
    def test_first_time_the_records_already_here_belong_to_this_account(self):
        self.fill("大")
        before = self.mine()
        self.assertEqual("first", self.come(BIG))
        self.assertEqual(before, self.mine())
        self.assertEqual([self.book.id_of(BIG)], [one["id"] for one in self.book.known])

    def test_same_account_changes_nothing(self):
        self.come(BIG)
        self.fill("大")
        before = tree(self.root)
        self.assertEqual("", self.come(BIG))
        self.assertEqual(before, tree(self.root))

    def test_a_new_account_starts_empty(self):
        self.fill("大")
        self.put("no_go.json", "电脑的")
        self.put("game_data/1/a.json", "电脑的")
        self.come(BIG)
        self.assertEqual("new", self.come(SMALL))
        self.assertEqual({}, self.mine())
        self.assertEqual("电脑的", (self.root / "no_go.json").read_text(encoding="utf-8"))
        self.assertEqual("电脑的", (self.root / "game_data/1/a.json").read_text(encoding="utf-8"))

    def test_there_and_back_is_the_same_to_the_byte(self):
        self.fill("大")
        big = self.mine()
        self.come(BIG)
        self.come(SMALL)
        self.fill("小")
        small = self.mine()
        self.assertEqual("back", self.come(BIG))
        self.assertEqual(big, self.mine())
        self.assertEqual("back", self.come(SMALL))
        self.assertEqual(small, self.mine())

    def test_everything_an_account_owns_is_on_the_list(self):
        """代码里往 user_data 写、跟着号走的，一样都不能漏。"""
        from src.kibo import chest_book, egg_sightings, sweep_store, swept, world_chests
        from src.kibo.battle import play, roster
        from src.kibo.channel import work
        from src.kibo.growth import mine as growth
        from src.kibo.petbox import store
        from src.tasks import hunt_hands
        import inspect
        files = (egg_sightings.FILE, chest_book.FILE, world_chests.FILE, world_chests._backup(), inspect.signature(sweep_store.SweepStore.__init__).parameters["path"].default, swept.ROOT, play.ROOT, roster.PATH,
                 work.HOME_FILE, work.GROWTH_FILE, work.TIER_FILE, growth.PATH, store.PATH, hunt_hands.STATE,
                 inspect.signature(KiboMarks.__init__).parameters["path"].default, inspect.signature(RecordBook.__init__).parameters["path"].default)
        for path in files:
            parts = Path(path).parts
            name = parts[parts.index("user_data") + 1]
            self.assertTrue(account.belongs(name), name)
        for name in ("home_read", "growth_read", "petbox_read"):
            self.assertTrue(account.belongs(name), name)

    def test_what_belongs_to_the_computer_stays(self):
        for name in ("accounts", "runs", "routes", "game_data", "terrain", "terrain_local", "no_go.json", "stuck_points.json", "boss_territory.json",
                     "flight_rates.json", "route_obstacles.json", "hunt_order.json", "ai", "ai_control", "mounts", "game_version.json", "game_server.json", "kibo_screenshots", "kibo_shots",
                     "game_settings.json"):
            self.assertFalse(account.belongs(name), name)
        self.assertTrue(account.belongs("capture_log.jsonl"), "今天投过几张星结卡，一个号一本账")

    def test_stops_when_something_is_already_there(self):
        self.fill("大")
        self.come(BIG)
        taken = self.put("eggs.json", "别动我", self.root / "accounts" / self.book.now)
        before = tree(self.root)
        with self.assertRaises(account.Taken) as caught:
            self.come(SMALL)
        self.assertIn("eggs.json", str(caught.exception))
        self.assertEqual(before, tree(self.root))
        self.assertEqual("别动我", taken.read_text(encoding="utf-8"))
        self.assertEqual(self.book.id_of(BIG), self.book.now)

    def test_a_busy_file_leaves_everything_as_it_was(self):
        self.fill("大")
        self.come(BIG)
        before = tree(self.root)
        real = os.rename

        def stuck(source, target):
            if Path(source).name == "petbox":
                raise PermissionError(13, "正被占着")
            real(source, target)
        with mock.patch.object(account.os, "rename", stuck), self.assertRaises(account.Busy) as caught:
            self.come(SMALL)
        self.assertIn("petbox", str(caught.exception))
        self.assertEqual(before, tree(self.root))
        self.assertEqual(self.book.id_of(BIG), self.book.now)
        self.assertEqual("new", self.come(SMALL))            # 放手以后再来一次就成

    @unittest.skipUnless(os.name == "nt", "只有 Windows 会因为文件开着挪不动")
    def test_a_really_open_file_leaves_everything_as_it_was(self):
        self.fill("大")
        self.come(BIG)
        before = self.mine()
        with (self.root / "petbox" / "大.json").open("rb"), self.assertRaises(account.Busy):
            self.come(SMALL)
        self.assertEqual(before, self.mine())
        self.come(SMALL)
        self.assertEqual({}, self.mine())

    @mock.patch.object(account, "MINE", FEW)
    def test_power_cut_anywhere_is_finished_next_time(self):
        """断在任何一步，下次打开都接着换完，两个号的东西一样不少。"""
        steps = 2 * len(account.MINE) + 2
        for cut in range(steps + 1):
            with self.subTest(cut=cut), tempfile.TemporaryDirectory() as folder:
                self.root = Path(folder)
                self.book = account.Accounts(self.root)
                self.fill("大")
                big = self.mine()
                self.come(BIG)
                self.come(SMALL)
                self.fill("小")
                small = self.mine()
                real, left = os.rename, [cut]

                def until_the_cut(source, target):
                    if left[0] == 0:
                        raise KeyboardInterrupt                      # 断电：退回去那一步也来不及做
                    left[0] -= 1
                    real(source, target)
                with mock.patch.object(account.os, "rename", until_the_cut):
                    try:
                        self.come(BIG)
                    except KeyboardInterrupt:
                        pass
                    else:
                        self.assertEqual(cut, steps)
                self.book = account.Accounts(self.root)
                self.assertEqual(cut < steps, self.book.recover())
                self.assertEqual(self.book.id_of(BIG), self.book.now)
                self.assertEqual(big, self.mine())
                self.come(SMALL)
                self.assertEqual(small, self.mine())
                self.assertFalse(self.book.recover())

    def test_power_cut_after_the_last_move(self):
        """都挪完了、还没记下现在是谁就断电。"""
        self.fill("大")
        self.come(BIG)
        with mock.patch.object(account.Accounts, "_settle", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.come(SMALL)
        book = account.Accounts(self.root)
        self.assertTrue(book.moving)
        self.assertTrue(book.recover())
        self.assertFalse(book.moving)
        self.assertEqual(book.id_of(SMALL), book.now)
        self.assertEqual({}, self.mine())

    @mock.patch.object(account, "MINE", FEW)
    def test_what_was_written_while_half_moved_belongs_to_nobody(self):
        """断在中间，下次打开又正好有文件被占着、接不下去：这会儿软件自己又写出来的，不知道是谁的。挪到一旁留着，不能算进新号，也不能因此永远换不完。"""
        for known in (True, False):
            for cut in range(2 * len(account.MINE) + 2):
                with self.subTest(known=known, cut=cut), tempfile.TemporaryDirectory() as folder:
                    self.root = Path(folder)
                    self.book = account.Accounts(self.root)
                    self.fill("大")
                    big = self.mine()
                    self.come(BIG)
                    small = {}
                    if known:
                        self.come(SMALL)
                        self.fill("小")
                        small = self.mine()
                        self.come(BIG)
                    real, left = os.rename, [cut]

                    def until_the_cut(source, target):
                        if left[0] == 0:
                            raise KeyboardInterrupt
                        left[0] -= 1
                        real(source, target)
                    with mock.patch.object(account.os, "rename", until_the_cut), suppress(KeyboardInterrupt):
                        self.come(SMALL)
                    self.book = account.Accounts(self.root)
                    if not self.book.moving:
                        continue
                    wrote = [name for name in ("kibo_marks.json", "eggs.json", "没见过的_read/a.json") if not (self.root / name).exists()]
                    for name in wrote:
                        self.put(name, "没主的")
                    self.assertTrue(self.book.recover())
                    self.assertEqual(small, self.mine())
                    strays = [name for name, data in tree(self.root).items() if data == "没主的".encode()]
                    self.assertEqual(len(wrote), len(strays))
                    self.assertTrue(all("/stray_" in name for name in strays), strays)
                    self.come(BIG)
                    self.assertEqual(big, self.mine())

    def test_nothing_moves_while_the_last_move_is_unfinished(self):
        self.fill("大")
        self.come(BIG)
        with mock.patch.object(account.Accounts, "_carry", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.come(SMALL)
        book = account.Accounts(self.root)
        with mock.patch.object(account.os, "rename", side_effect=PermissionError(13, "占着")), self.assertRaises(account.Busy):
            book.turn(book.id_of(THIRD))                     # 先得把上次的换完
        self.assertEqual("new", book.turn(book.id_of(THIRD)))
        self.assertEqual(3, len(book.known))
        self.assertEqual({}, self.mine())


class WhoseRunTest(Case):
    def test_without_accounts_every_run_counts(self):
        self.assertTrue(self.book.owns("", "2026-12-22 19:00:00"))
        self.assertTrue(self.book.owns("abcd1234", "2026-12-22 19:00:00"))

    def test_runs_without_a_name_belong_to_the_first_account(self):
        self.come(BIG)
        self.assertTrue(self.book.owns("", "2026-12-20 19:00:00"))
        big = self.book.tag
        self.come(SMALL)
        self.assertFalse(self.book.owns("", "2026-12-20 19:00:00"))
        self.assertFalse(self.book.owns(big, "2026-12-22 19:00:00"))
        self.assertTrue(self.book.owns(self.book.tag, "2026-12-22 19:00:00"))
        self.assertEqual(8, len(big))

    def test_an_account_put_away_by_hand_owns_the_runs_before_that(self):
        """旧号是手动收起来的：它收起来以前的趟归它，以后的归软件头一个认出来的号。"""
        folder = self.root / "accounts" / "old_20261222"
        marks = self.put("kibo_marks.json", "{}", folder)
        os.utime(marks, (at := datetime(2026, 12, 22, 19, 35, tzinfo=BEIJING).timestamp(), at))
        self.put("特殊奇波位置.md", "后来导出的不算", folder)
        self.come(SMALL)
        self.assertEqual(["old_20261222", self.book.now], [one["id"] for one in self.book.known])
        self.assertFalse(self.book.owns("", "2026-12-22 19:19:58"))
        self.assertTrue(self.book.owns("", "2026-12-22 20:35:39"))
        self.come(THIRD)
        self.assertFalse(self.book.owns("", "2026-12-22 19:19:58"))
        self.assertFalse(self.book.owns("", "2026-12-22 20:35:39"))
        self.assertEqual({"kibo_marks.json", "特殊奇波位置.md"}, set(tree(folder)))


class RunsTest(Case):
    """每趟记下是哪个号跑的，「今天扫过哪里」「上一趟」「每趟结果」只算这个号的。"""

    def setUp(self):
        super().setUp()
        self.runs = self.root / "runs"

    def fly(self, name, who="", *before):
        """一趟假的记录。before 是写在前头的几行：别的线程也会往里写，记账号的那行不一定正好第一。"""
        fix = {"type": "flight", "located_fix": True, "region": "xysg", "x": 4000, "y": 4000}
        rows = [*before, *([{"type": "flight", "account": who}] if who else ()), dict(fix, t=1.), dict(fix, t=300.)]
        self.put(f"{name}/log.jsonl", "".join(json.dumps({"t": 0., **row}) + "\n" for row in rows), self.runs)
        return self.runs / name

    def test_reads_whose_run_it_was(self):
        self.assertEqual("abcd1234", account.of_run(self.fly("20261222_190000", "abcd1234", {"event": "开头"}, {"frame": None})))
        self.assertEqual("", account.of_run(self.fly("20261222_191000")))
        self.assertEqual("", account.of_run(self.runs / "没有这一趟"))
        self.put("20261222_192000/log.jsonl", '{"t": 0, "account": "abc', self.runs)
        self.assertEqual("", account.of_run(self.runs / "20261222_192000"))

    def test_the_real_recorder_writes_it_where_it_is_found(self):
        from src.kibo.run_recorder import RunRecorder
        recorder = RunRecorder(self.runs)
        recorder.flight(account="abcd1234")
        recorder.event("跑图记录")
        recorder.close()
        self.assertEqual("abcd1234", account.of_run(recorder.folder))

    def test_every_run_says_whose_it_is_before_anything_else(self):
        """记账号那一行要在认准以后、旁听画面之前写，任务停了还能马上停。"""
        import inspect
        from src.tasks.KiboRouteTask import KiboRouteTask
        lines = [line.strip() for line in inspect.getsource(KiboRouteTask._run_route).splitlines()]
        at = lines.index("self._recorder = RunRecorder()")
        self.assertTrue(lines[at + 1].startswith("if (order := self._meet_account(hunt)) is None and hunt:"), lines[at + 1])
        meet = inspect.getsource(KiboRouteTask._meet_account)
        self.assertIn("self._recorder.flight(account=account.meet(self.sleep))", meet)

    def test_swept_only_counts_this_account(self):
        from src.kibo import swept
        self.come(BIG)
        big = self.book.tag
        self.fly("20261222_100000")                          # 软件还不认得号的时候跑的，算第一个号的
        self.fly("20261222_110000", big)
        names = lambda: [folder.name for folder, _last in swept.runs_of(DAY, self.runs)]
        with mock.patch.object(account, "at", lambda root: self.book if Path(root) == self.root else None):
            self.assertEqual(["20261222_100000", "20261222_110000"], names())
            self.come(SMALL)
            self.assertEqual([], names())
            self.fly("20261222_210000", self.book.tag)
            self.assertEqual(["20261222_210000"], names())
            self.come(BIG)
            self.assertEqual(["20261222_100000", "20261222_110000"], names())

    def test_last_run_and_run_list_only_show_this_account(self):
        from src.kibo.run_index import Run, RunIndex
        run = lambda name, **more: Run(id=name, day=DAY, start=f"2026-12-22 {name[9:11]}:00:00", end=f"2026-12-22 {name[9:11]}:40:00", ended="done",
                                       regions=("xysg",), minutes={"xysg": 30.}, **more)
        with mock.patch.object(account, "at", lambda root: self.book):
            index = RunIndex(self.runs)
            self.come(BIG)
            self.fly("20261222_110000", self.book.tag)
            index.append(run("20261222_100000"), run("20261222_110000"))
            self.assertEqual(self.book.tag, index.last().who)                         # 界面不用管是谁跑的，从记录里看
            self.assertEqual(["20261222_110000", "20261222_100000"], [one.id for one in index.recent(9)])
            self.assertIs(index.recent(9), index.recent(99))                          # 没变就是同一份，界面不用重画
            version = index.version
            self.come(SMALL)
            self.assertIsNone(index.last())
            self.assertGreater(index.version, version)
            self.assertTrue(index.ran_before)                                         # 以前用过这个软件，不再从头教
            self.assertEqual((30, False), index.typical(("xysg",))[:1] + (False,))    # 飞一遍要多久是电脑的事，两个号的都算
            self.fly("20261222_210000", self.book.tag)
            index.append(run("20261222_210000"))
            self.assertEqual(["20261222_210000"], [one.id for one in index.recent(9)])
            again = RunIndex(self.runs)                                               # 重开软件
            self.assertEqual(["20261222_210000"], [one.id for one in again.recent(9)])
            self.come(BIG)
            self.assertEqual("20261222_110000", again.last().id)


class NameTest(Case):
    def test_names(self):
        self.come(BIG)
        self.come(SMALL)
        self.assertEqual(["第 1 个号", "第 2 个号"], [self.book.title(one["id"]) for one in self.book.known])
        self.book.rename(self.book.known[0]["id"], "  大号 ")
        self.assertEqual("大号", account.Accounts(self.root).title(self.book.known[0]["id"]))
        self.book.rename(self.book.known[0]["id"], "")
        self.assertEqual("第 1 个号", self.book.title(self.book.known[0]["id"]))


def mark(id, x, y, at, region="xysg", **more):
    return dict(id=id, region=region, x=x, y=y, edge=False, samples=[[x, y]], hits=3, precise_hits=3, verified_frames=True, first=at, last=at,
                source="小地图图标推算", radius=8, **more)


class ClaimTest(Case):
    """「这就是以前那个号」：旧号的那一份接上，现在这个号自己新记的并进去。"""

    def setUp(self):
        super().setUp()
        self.old = self.root / "accounts" / "old_20261222"
        self.fill("旧", self.old)
        at = NOW.timestamp()
        self.put("kibo_marks.json", json.dumps(dict(day=DAY, marks=[mark("a", 1000, 1000, at - 7200)], deleted=[])), self.old)
        RecordBook(self.old / "kibo_records.jsonl.new").add("xysg", 1000, 1000, None, "map_minimap", now=at - 7200, mark_id="a")
        os.replace(self.old / "kibo_records.jsonl.new", self.old / "kibo_records.jsonl")
        self.put("eggs.json", json.dumps({"xysg": {"1": ["有", "2026-12-22T19:00:00+08:00"], "2": ["有", "2026-12-22T19:00:00+08:00"]}}), self.old)
        self.put("map_sweep.json", json.dumps({"sweep": {"day": DAY, "who": "旧"}}), self.old)
        self.put("特殊奇波位置.md", "导出的", self.old)
        self.come(SMALL)                                     # 装上这一版的时候开着的是新号
        self.come(BIG)                                       # 换回旧号，软件还不知道它就是旧号
        self.put("kibo_marks.json", json.dumps(dict(day=DAY, marks=[mark("b", 5000, 5000, at), mark("c", 1010, 1000, at)], deleted=[])))
        book = RecordBook(self.root / "kibo_records.jsonl")
        book.add("xysg", 5000, 5000, None, "map_minimap", now=at, mark_id="b")
        self.put("eggs.json", json.dumps({"xysg": {"2": ["捡了", "2026-12-22T20:59:00+08:00"], "3": ["有", "2026-12-22T20:59:00+08:00"]}}))
        self.put("map_sweep.json", json.dumps({"sweep": {"day": DAY, "who": "新"}}))
        self.put("swept/新.npz", "新")
        self.put("growth/plan.json", "新")

    def claim(self):
        self.book.claim("old_20261222")

    def test_the_old_records_come_back_and_the_new_ones_join_them(self):
        big = self.book.now
        self.claim()
        data = json.loads((self.root / "kibo_marks.json").read_text(encoding="utf-8"))
        self.assertEqual({"a", "b"}, {one["id"] for one in data["marks"]})       # c 离 a 只有几米，是同一只
        self.assertEqual({"a", "b"}, {one.mark_id for one in RecordBook(self.root / "kibo_records.jsonl").all()})
        eggs = json.loads((self.root / "eggs.json").read_text(encoding="utf-8"))["xysg"]
        self.assertEqual({"1": "有", "2": "捡了", "3": "有"}, {nest: row[0] for nest, row in eggs.items()})
        self.assertEqual("旧", json.loads((self.root / "map_sweep.json").read_text(encoding="utf-8"))["sweep"]["who"])
        self.assertEqual({"旧.json", "新.npz"}, {path.name for path in (self.root / "swept").iterdir()})
        self.assertEqual({"旧.json", "plan.json"}, {path.name for path in (self.root / "growth").iterdir()})
        self.assertEqual("battle_roster.json 旧", (self.root / "battle_roster.json").read_text(encoding="utf-8"))
        self.assertEqual(big, self.book.now)
        self.assertEqual([big, self.book.id_of(SMALL)], [one["id"] for one in self.book.known])        # 顺序不变，还是第 1 个号
        self.assertTrue(self.book.owns("", "2026-12-20 19:00:00"))                                     # 以前那些趟也归它

    def test_two_marks_on_different_spawn_points_stay_two(self):
        """离得近，可是各自对上了不同的刷新点，就是两只。老的黑名单只有坐标、没有编号，不能当成同一条。"""
        from src.kibo.kibo_marks import joined
        at = NOW.timestamp()
        one, two = mark("a", 1000, 1000, at, snap={"id": "甲"}), mark("b", 1010, 1000, at, snap={"id": "乙"})
        gone = [{"region": "xysg", "x": 3000., "y": 3000.}, {"region": "xysg", "x": 6000., "y": 6000.}]
        both = joined(dict(day=DAY, marks=[one], deleted=gone[:1]), dict(day=DAY, marks=[two], deleted=gone))
        self.assertEqual((["a", "b"], gone), ([m["id"] for m in both["marks"]], both["deleted"]))

    def test_what_was_new_is_also_kept_aside(self):
        self.claim()
        aside, = (self.root / "accounts" / self.book.now).glob("before_*")
        self.assertIn('"b"', (aside / "kibo_marks.json").read_text(encoding="utf-8"))

    def test_the_newer_day_wins(self):
        self.put("kibo_marks.json", json.dumps(dict(day="2026-12-23", marks=[mark("b", 5000, 5000, NOW.timestamp() + 86400)], deleted=[])))
        self.put("map_sweep.json", json.dumps({"sweep": {"day": "2026-12-23", "who": "新"}}))
        self.claim()
        data = json.loads((self.root / "kibo_marks.json").read_text(encoding="utf-8"))
        self.assertEqual(("2026-12-23", ["b"]), (data["day"], [one["id"] for one in data["marks"]]))
        self.assertEqual("新", json.loads((self.root / "map_sweep.json").read_text(encoding="utf-8"))["sweep"]["who"])

    def test_opened_chests_from_both_sides_are_kept(self):
        """两边都标过宝箱：接回来是两份合在一起，同一处照接回来的那一笔。哪一边正本没了、坏了，用它的 .bak，也不能丢。"""
        from src.kibo import world_chests
        import shutil
        text = lambda **ids: json.dumps({"schema": 1, "opened": {id.replace("_", ":"): [f"2026-12-{day}T09:00:00+08:00", "你"] for id, day in ids.items()}})
        whole, damaged = "world_chests.json", "world_chests.json.bak"
        for case, there, here in (("都有正本", {whole: text(p_1="20", p_2="20")}, {whole: text(p_2="22", p_3="22")}),
                                  ("旧的只剩备份", {damaged: text(p_1="20", p_2="20")}, {whole: text(p_2="22", p_3="22")}),
                                  ("新的只剩备份", {whole: text(p_1="20", p_2="20")}, {damaged: text(p_2="22", p_3="22")}),
                                  ("旧的正本坏了", {whole: "{", damaged: text(p_1="20", p_2="20")}, {whole: text(p_2="22", p_3="22"), damaged: text(p_3="22")})):
            with self.subTest(case), tempfile.TemporaryDirectory() as folder:
                copy = Path(folder) / "user_data"
                shutil.copytree(self.root, copy)
                for root, files in ((copy / "accounts/old_20261222", there), (copy, here)):
                    for name in (whole, damaged):
                        (root / name).unlink(missing_ok=True)
                    for name, words in files.items():
                        self.put(name, words, root)
                account.Accounts(copy).claim("old_20261222")
                with mock.patch.object(world_chests, "FILE", copy / whole):
                    self.assertEqual({"p:1": "20", "p:2": "20", "p:3": "22"}, {id: row[0][8:10] for id, row in world_chests.opened().items()})

    def test_there_and_back_after_claiming(self):
        self.claim()
        mine = self.mine()
        self.come(SMALL)
        self.come(BIG)
        self.assertEqual(mine, self.mine())

    @mock.patch.object(account, "MINE", FEW)
    def test_power_cut_while_claiming(self):
        import shutil
        for name in account.MINE ^ set(ALL):                 # 每一样的挪法都一样，留几样就够
            for folder in (self.root, self.old):
                shutil.rmtree(folder / name) if (folder / name).is_dir() else (folder / name).unlink(missing_ok=True)
        big = self.book.now
        for cut in range(30):
            with self.subTest(cut=cut), tempfile.TemporaryDirectory() as folder:
                copy = Path(folder) / "user_data"
                shutil.copytree(self.root, copy)
                real, left = account._rename, [cut]

                def until_the_cut(source, target):
                    if left[0] == 0:
                        raise KeyboardInterrupt
                    left[0] -= 1
                    real(source, target)
                book, whole = account.Accounts(copy), False
                with mock.patch.object(account, "_rename", until_the_cut):
                    try:
                        book.claim("old_20261222")
                        whole = True
                    except KeyboardInterrupt:
                        pass
                book = account.Accounts(copy)
                self.assertEqual(not whole, book.recover())
                data = json.loads((copy / "kibo_marks.json").read_text(encoding="utf-8"))
                self.assertEqual({"a", "b"}, {one["id"] for one in data["marks"]})
                self.assertEqual({"a", "b"}, {one.mark_id for one in RecordBook(copy / "kibo_records.jsonl").all()})
                self.assertEqual({"旧.json", "新.npz"}, {path.name for path in (copy / "swept").iterdir()})
                self.assertEqual([big, book.id_of(SMALL)], [one["id"] for one in book.known])
                if whole:
                    return
        self.fail("30 步还没换完")

    def test_only_an_account_put_away_by_hand_can_be_claimed(self):
        with self.assertRaises(ValueError):
            self.book.claim(self.book.id_of(SMALL))
        self.assertEqual(["old_20261222"], [one["id"] for one in self.book.known if self.book.claimable(one)])
        self.claim()
        self.assertEqual([], [one["id"] for one in self.book.known if self.book.claimable(one)])


class BackupTest(Case):
    """手动收起来的那个文件夹是那个号唯一一份备份：只读。不管怎么换、怎么接、断在哪，里面一个字节、一个时间都不能变。"""
    NAME = "old_20261222"

    def setUp(self):
        super().setUp()
        self.backup = self.root / "accounts" / self.NAME
        self.fill("旧", self.backup)
        at = NOW.timestamp()
        self.put("kibo_marks.json", json.dumps(dict(day=DAY, marks=[mark("a", 1000, 1000, at)], deleted=[])), self.backup)
        self.put("kibo_records.jsonl", "", self.backup)
        RecordBook(self.backup / "kibo_records.jsonl").add("xysg", 1000, 1000, None, "map_minimap", now=at, mark_id="a")
        self.put("eggs.json", "{}", self.backup)
        self.put("map_sweep.json", json.dumps({"sweep": {"day": DAY}}), self.backup)
        self.put("特殊奇波位置.md", "导出的", self.backup)
        for path in self.backup.rglob("*"):
            os.utime(path, (at - 5000, at - 5000))
            if path.is_file():
                os.chmod(path, 0o444)                        # 标成了只读也一样接得上，拷出来的要能写
                self.addCleanup(os.chmod, path, 0o666)
        self.before = self.look()
        self.moved = []
        for name in ("rename", "replace"):
            real = getattr(os, name)
            self.enterContext(mock.patch.object(os, name, lambda source, target, real=real, **more: (self.moved.append((source, target)), real(source, target, **more))[1]))

    def look(self):
        return {path.relative_to(self.backup).as_posix(): (path.stat().st_mtime_ns, path.read_bytes() if path.is_file() else None) for path in [self.backup, *self.backup.rglob("*")]}

    def tearDown(self):
        self.assertEqual(self.before, self.look())
        for pair in self.moved:
            for path in pair:
                self.assertNotIn(self.NAME, Path(path).parts, pair)

    def test_switching_back_and_forth(self):
        self.fill("新")
        for uid in (SMALL, BIG, SMALL, THIRD, BIG, SMALL):
            self.come(uid)
        self.assertTrue(self.book.claimable(self.book.known[0]))

    def test_it_is_never_taken_for_an_account_folder(self):
        self.come(SMALL)
        with self.assertRaises(ValueError):
            self.book.turn(self.NAME)
        self.assertEqual(self.book.id_of(SMALL), self.book.now)

    def test_claiming_copies_it(self):
        self.come(SMALL)
        self.come(BIG)
        self.fill("一会儿")
        with self.assertLogs("src.kibo.account", logging.WARNING):                 # 这一会儿新记的读不出来也不碍事，原样留在旁边
            self.book.claim(self.NAME)
        self.assertEqual("battle_roster.json 旧", (self.root / "battle_roster.json").read_text(encoding="utf-8"))
        self.assertEqual(["a"], [one["id"] for one in json.loads((self.root / "kibo_marks.json").read_text(encoding="utf-8"))["marks"]])
        self.assertNotIn("特殊奇波位置.md", os.listdir(self.root))                 # 导出的不是记录，不跟着来
        self.assertTrue(all(os.access(path, os.W_OK) for path in self.root.iterdir()))
        self.put("eggs.json", "后来又记了")                                       # 往后写的都写在自己那份上
        self.put("swept/后来的.npz", "后来的")
        self.come(SMALL)
        self.come(BIG)
        self.assertEqual("后来又记了", (self.root / "eggs.json").read_text(encoding="utf-8"))

    @mock.patch.object(account, "MINE", FEW)
    def test_power_cut_while_claiming(self):
        for step in ("copytree", "copyfile"):
            self.come(SMALL)
            self.come(BIG)
            with mock.patch.object(account.shutil, step, side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                self.book.claim(self.NAME)                   # 拷到一半断电：眼前的一样没动，再点一次就是
            self.assertFalse(self.book.moving)
        self.book.claim(self.NAME)
        self.assertEqual("swept 旧", (self.root / "swept" / "旧.json").read_text(encoding="utf-8"))

    def test_a_broken_list_of_accounts(self):
        self.come(SMALL)
        (self.root / "accounts/index.json").write_text("坏了", encoding="utf-8")
        with self.assertLogs("src.kibo.account", logging.WARNING):
            self.book = account.Accounts(self.root)
        self.come(SMALL)
        self.come(BIG)

    def test_full_disk_while_copying(self):
        self.come(SMALL)
        self.fill("新")
        mine = self.mine()
        with mock.patch.object(account.shutil, "copyfile", side_effect=OSError(28, "满了")), self.assertRaises(OSError):
            self.book.claim(self.NAME)
        self.assertEqual(mine, self.mine())
        self.assertFalse(self.book.moving)


class OthersTest(Case):
    def test_only_today_only_sure_and_the_files_are_not_touched(self):
        at = NOW.timestamp()
        self.come(BIG)
        self.put("kibo_marks.json", json.dumps(dict(day=DAY, deleted=[], marks=[
            mark("a", 1000, 1000, at), mark("看错的", 2000, 2000, at, doubt="多半看错了"), mark("同一只", 1000, 1001, at, same_as="a"),
            {**mark("只看到方向", 3000, 3000, at), "precise_hits": 0}])))
        self.come(SMALL)
        before = tree(self.root)
        (who, marks), = self.book.others_today()
        self.assertEqual((self.book.known[0]["id"], ["a"]), (who, [one["id"] for one in marks]))
        self.now = NOW + timedelta(hours=8)                  # 过了凌晨 4 点，整张图刷新了
        self.assertEqual([], self.book.others_today())
        self.assertEqual(before, tree(self.root))


class SheetTest(Case):
    """别的号今天找到的，存成一份清单加图。"""

    def save(self, marks, **more):
        from src.kibo import mark_sheet, place_text
        crops = []

        class Map:
            display = {2: np.zeros((4096, 4096, 3), np.uint8)}

            def original_crop(self, left, top, right, bottom):
                crops.append((left, top, right, bottom))
                return np.zeros((bottom - top, right - left, 3), np.uint8)
        with mock.patch.object(place_text, "portals", lambda: {"xysg": (("唤雷遗迹", 4000., 4000.),), "fls": (("观景台", 100., 100.),)}):
            folder = mark_sheet.save("大/号", DAY, marks, self.root / "found_sheets", maps={"xysg": Map(), "fls": Map()}, **more)
        self.assertTrue(all(0 <= left < right <= 8192 and 0 <= top < bottom <= 8192 for left, top, right, bottom in crops), crops)
        return folder

    def test_a_list_and_a_picture_for_each_map(self):
        from PIL import Image
        at = NOW.timestamp()
        marks = [mark("a", 4000, 3500, at - 3600, snap={"kibo": [["霜爪", .7], ["石一", .3]]}), mark("b", 50, 50, at, region="fls"), mark("c", 8190, 8190, at)]
        folder = self.save(marks, kinds={"a": "闪光"})
        self.assertEqual({"清单.txt", "新芽山谷.jpg", "弗利斯城邦.jpg"}, {path.name for path in folder.iterdir()})
        self.assertEqual("2026-12-22_大_号", folder.name)      # 起的名字里有斜杠也存得下
        text = (folder / "清单.txt").read_text(encoding="utf-8")
        for word in ("大/号", "一共 3 只", "唤雷遗迹传送点北边", "闪光", "霜爪", "20:00", "凌晨 4 点"):
            self.assertIn(word, text)
        self.assertEqual(["1", "2", "3"], [line.split("　")[0] for line in text.splitlines() if line[:1].isdigit()])
        for name in ("新芽山谷.jpg", "弗利斯城邦.jpg"):
            with Image.open(folder / name) as picture:
                self.assertTrue(600 <= picture.width <= 2400 and picture.height <= 4000, picture.size)
        self.assertEqual(folder, self.save(marks))            # 再存一次就换成新的

    def test_many_on_one_map(self):
        self.save([mark(str(i), 1000 + 300 * i, 2000, NOW.timestamp()) for i in range(11)])


# ---- 盯着现在是哪个号 ----
class KeeperCase(Case):
    def setUp(self):
        super().setUp()
        self.clock, self.uid, self.told = 100., "", []
        self.marks = KiboMarks(self.root / "kibo_marks.json", clock=lambda: self.now.timestamp())
        self.keeper = self.make()

    def make(self):
        self.book.join(self.marks.reload, leave=self.marks.save)
        return account.Keeper(self.book, lambda: self.uid, self.marks, tell=lambda *said: self.told.append(said), clock=lambda: self.clock)

    def tick(self, uid=None, *, here=True, times=1, busy=False):
        """过一秒看一眼。"""
        self.uid = self.uid if uid is None else uid
        for _ in range(times):
            self.clock += 1
            self.now += timedelta(seconds=1)
            self.keeper.tick(here=here, busy=busy)

    def see(self, x, y, **more):
        """定位线程这时候正好看到一只。"""
        return self.marks.observe("xysg", x, y, False, frame_key=self.clock, **more)

    def on_map(self):
        return [round(one["x"]) for one in self.marks.marks()]


class KeeperTest(KeeperCase):
    def test_first_account_is_registered_quietly(self):
        self.tick(BIG, times=account.NEW)
        self.assertTrue(self.keeper.sure)
        self.assertEqual(self.book.id_of(BIG), self.book.now)
        self.assertEqual([], self.told)

    def test_two_looks_are_enough_for_a_known_account(self):
        self.tick(BIG, times=account.NEW)
        self.tick(SMALL, here=False, times=60)
        self.told.clear()
        self.tick(BIG, here=False, times=account.AWAY_S + 1 + account.KNOWN)
        self.assertEqual(self.book.id_of(BIG), self.book.now)
        self.assertEqual(["back"], [said[0] for said in self.told])

    def test_one_look_is_not_enough(self):
        self.tick(BIG, times=1)
        self.assertFalse(self.keeper.sure)

    def test_two_different_readings_do_not_count(self):
        self.tick(BIG, times=account.NEW)
        self.tick("", here=False, times=account.AWAY_S + 1)
        for _ in range(10):
            self.tick(SMALL)
            self.tick(BIG[:-1] + "9")
        self.assertFalse(self.keeper.sure)
        self.assertEqual(self.book.id_of(BIG), self.book.now)
        self.assertEqual([], self.told)

    def test_switching_starts_from_zero_and_says_so(self):
        self.tick(BIG, times=account.NEW)
        self.see(1000, 1000)
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.tick(SMALL, times=account.NEW)
        self.assertEqual(["new"], [said[0] for said in self.told])
        self.assertEqual([], self.on_map())
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.tick(BIG, times=2)
        self.assertEqual([1000], self.on_map())

    def test_one_wrong_digit_is_a_misreading(self):
        """连着认错成同一个数也可能：画面一直没动。只差一位的不当成新号。"""
        self.tick(BIG, times=account.NEW)
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.tick(BIG[:-1] + "9", times=10)
        self.assertEqual(self.book.id_of(BIG), self.book.now)
        self.assertEqual(1, len(self.book.known))

    def test_unreadable_for_a_minute_means_nothing_changed(self):
        self.tick(BIG, times=account.NEW)
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.assertFalse(self.keeper.sure)
        self.tick("", here=True, times=account.GIVE_UP_S + 1)
        self.assertTrue(self.keeper.sure)
        self.assertEqual(self.book.id_of(BIG), self.book.now)
        self.assertEqual([], self.told)

    def test_no_reading_while_standing_in_the_world(self):
        self.tick(BIG, times=account.NEW)
        self.keeper.read = mock.Mock(return_value=BIG)
        self.tick(times=200)
        self.keeper.read.assert_not_called()

    def test_not_while_flying(self):
        self.tick(BIG, times=account.NEW)
        before = tree(self.root)
        self.tick(SMALL, here=False, busy=True, times=200)
        self.assertEqual(before, tree(self.root))
        self.assertTrue(self.keeper.sure)                    # 跑图开头认过了，中途不会换号
        self.tick(here=True, times=account.NEW)              # 跑完再认一遍：掉线那会儿可能是用另一个号登进去的
        self.assertEqual(self.book.id_of(SMALL), self.book.now)

    def test_a_kibo_seen_while_unsure_lands_on_the_right_account(self):
        self.tick(BIG, times=account.NEW)
        self.see(1000, 1000)
        self.tick("", here=False, times=account.AWAY_S + 1)
        got = self.see(5000, 5000)                           # 换好号刚进大世界，还没认出来是谁
        self.assertFalse(is_confirmed(got))          # 先不算数，也就不会写进长期记录
        self.assertEqual([1000], self.on_map())
        seen_at = self.now.timestamp()
        self.clock += 1
        self.see(5000, 5000)                                 # 看准过两眼，补记时才进长期记录
        self.tick(SMALL, times=account.NEW)
        self.assertEqual([5000], self.on_map())
        self.assertEqual(seen_at, self.marks.marks()[0]["first"])                    # 照原来看到的时刻
        record, = RecordBook(self.root / "kibo_records.jsonl").all()
        self.assertEqual(self.marks.marks()[0]["id"], record.mark_id)
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.tick(BIG, times=2)
        self.assertEqual([1000], self.on_map())

    def test_a_kibo_seen_while_unsure_is_not_lost_when_nothing_changed(self):
        self.tick(BIG, times=account.NEW)
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.see(5000, 5000)
        self.tick(BIG, times=2)
        self.assertEqual([5000], self.on_map())

    def test_never_gives_up_on_a_known_change(self):
        """认出来换了号、只是挪不动的，等再久也不能当成没换。"""
        self.fill("大")
        self.tick(BIG, times=account.NEW)
        self.tick("", here=False, times=account.AWAY_S + 1)
        with mock.patch.object(account.os, "rename", side_effect=PermissionError(13, "占着")):
            self.tick(SMALL, times=2 * account.GIVE_UP_S)
        self.assertFalse(self.keeper.sure)

    def test_never_recognised_means_nothing_is_held_back(self):
        """从没认出过号（没截到画面、那一行被挡着）：没有别人可混，看到的照旧马上记。"""
        self.see(1000, 1000)
        self.assertEqual([1000], self.on_map())
        self.tick("", here=True, times=5)
        self.see(5000, 5000)
        self.assertEqual([1000, 5000], sorted(self.on_map()))
        self.tick(BIG, times=account.NEW)                    # 后来认出来了，眼前这些就是它的
        self.assertEqual([1000, 5000], sorted(self.on_map()))

    def test_unsure_while_some_other_task_runs_is_still_settled(self):
        """录制路线这类任务自己不问，一录半小时：不能让看到的一直攒着。"""
        self.tick(BIG, times=account.NEW)
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.see(5000, 5000)
        self.tick(BIG, busy=True, times=account.KNOWN)
        self.assertTrue(self.keeper.sure)
        self.assertEqual([5000], self.on_map())

    def test_another_account_in_the_middle_of_an_errand(self):
        """做到一半才看清是另一个号：不能这时候换，叫它停下，停了再换。"""
        self.tick(BIG, times=account.NEW)
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.keeper.clash = mock.Mock()
        self.see(5000, 5000)
        self.tick(SMALL, busy=True, times=account.NEW + 2)
        self.keeper.clash.assert_called()
        self.tick(SMALL, busy=True, times=2 * account.GIVE_UP_S)         # 录制这类叫不停的，等再久也不能当成没换
        self.assertFalse(self.keeper.sure)
        self.assertEqual(self.book.id_of(BIG), self.book.now)
        self.assertEqual([], self.on_map())
        self.tick(SMALL)
        self.assertEqual(self.book.id_of(SMALL), self.book.now)
        self.assertEqual([5000], self.on_map())

    def test_letting_go_when_the_watching_itself_is_broken(self):
        self.tick(BIG, times=account.NEW)
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.see(5000, 5000)
        self.keeper.let_go()
        self.assertEqual([5000], self.on_map())

    def test_busy_files_are_tried_again(self):
        self.fill("大")
        self.tick(BIG, times=account.NEW)
        self.tick("", here=False, times=account.AWAY_S + 1)
        with mock.patch.object(account.os, "rename", side_effect=PermissionError(13, "占着")):
            self.tick(SMALL, times=account.NEW + 5)
            self.assertFalse(self.keeper.sure)
            self.assertEqual(self.book.id_of(BIG), self.book.now)
            self.see(5000, 5000)
            self.assertEqual([], self.on_map())
            self.tick(SMALL, times=account.TRIES)
            self.assertEqual(["stuck"], [said[0] for said in self.told])             # 只说一次
        self.tick(SMALL)
        self.assertEqual(self.book.id_of(SMALL), self.book.now)
        self.assertEqual([5000], self.on_map())
        self.assertEqual(["stuck", "new"], [said[0] for said in self.told])

    def test_something_still_being_written_is_waited_for(self):
        writing = [True]

        class Page:
            def forget(self): ...
            def writing(self): return writing[0]
        page = Page()
        self.book.join(page.forget, busy=page.writing)
        self.tick(BIG, times=account.NEW)
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.tick(SMALL, times=account.NEW + 2)
        self.assertEqual(self.book.id_of(BIG), self.book.now)
        writing.clear()
        writing.append(False)
        self.tick(SMALL)
        self.assertEqual(self.book.id_of(SMALL), self.book.now)

    def test_what_is_not_saved_yet_is_saved_before_leaving(self):
        self.tick(BIG, times=account.NEW)
        left = []

        class Store:
            def reload(self): left.append("读")
            def flush(self): left.append("存")
        store = Store()
        self.book.join(store.reload, leave=store.flush)
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.tick(SMALL, times=account.NEW)
        self.assertEqual(["存", "读"], left)
        del store                                            # 页面关了，不用谁来退
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.tick(BIG, times=2)
        self.assertEqual(["存", "读"], left)

    def test_joining_twice_counts_once(self):
        """主窗口重建过，同一份标记会再登记一遍。"""
        self.tick(BIG, times=account.NEW)
        self.book.join(self.marks.reload, leave=self.marks.save)
        with mock.patch.object(self.marks, "_read", wraps=self.marks._read) as read:
            self.come(SMALL)
        read.assert_called_once()

    def test_unfinished_move_is_finished_before_anything_else(self):
        self.fill("大")
        self.tick(BIG, times=account.NEW)
        with mock.patch.object(account.Accounts, "_carry", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            self.come(SMALL)
        self.book = account.Accounts(self.root)
        self.keeper = self.make()
        self.tick("", here=False)                            # 游戏还没开
        self.assertEqual(self.book.id_of(SMALL), self.book.now)
        self.assertFalse(self.book.moving)


class MeetTest(KeeperCase):
    """跑图、作业开头叫的那一声。"""

    def setUp(self):
        super().setUp()
        self.naps = []

    def nap(self, seconds):
        self.naps.append(seconds)
        self.clock += seconds
        self.now += timedelta(seconds=seconds)

    def test_returns_at_once_when_sure(self):
        self.tick(BIG, times=account.NEW)
        self.assertEqual(self.book.tag, self.keeper.meet(self.nap))
        self.assertEqual([], self.naps)
        self.assertEqual(8, len(self.book.tag))

    def test_waits_until_it_knows(self):
        self.tick(BIG, times=account.NEW)
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.uid = SMALL
        tag = self.keeper.meet(self.nap)
        self.assertEqual(self.book.id_of(SMALL)[:8], tag)
        self.assertEqual("new", self.told[-1][0])

    def test_gives_up_and_goes_on_as_before(self):
        self.tick(BIG, times=account.NEW)
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.assertEqual(self.book.id_of(BIG)[:8], self.keeper.meet(self.nap))
        self.assertLessEqual(sum(self.naps), account.MEET_S + 1)

    def test_going_on_as_before_is_not_proof(self):
        """认不出来、当还是上次那个的：记记录可以将就，动他的编队不行（docs/spec/outfit.md）。"""
        with mock.patch.object(account, "_keeper", self.keeper):
            self.assertEqual("", account.proven())
            self.tick(BIG, times=account.NEW)
            self.assertEqual(self.book.tag, account.proven())
            self.tick("", here=False, times=account.AWAY_S + 1)
            self.assertEqual("", account.proven())
            self.keeper.meet(self.nap)
            self.assertEqual(("", True), (account.proven(), self.keeper.sure))
        with mock.patch.object(account, "_keeper", None):
            self.assertEqual("", account.proven())

    def test_logged_in_again_halfway(self):
        """跑到一半掉线重新登进去的：记录照旧算开始那个号的，动编队的要重新认准。还是同一个号才还给它；是别的号、一直看不清的不给，也不换过去。"""
        for uid, good in ((BIG, True), (SMALL, False), ("", False)):
            self.keeper = self.make()
            with self.subTest(uid=len(uid), good=good), mock.patch.object(account, "_keeper", self.keeper):
                self.tick(BIG, times=account.NEW)
                self.tick(BIG, busy=True)
                self.assertEqual(self.book.tag, account.proven())
                now = self.book.now
                with mock.patch("src.kibo.swept.flying", return_value=object()):
                    account.entered(self.nap)
                self.assertEqual(("", True, []), (account.proven(), self.keeper.sure, self.naps))
                self.tick(uid, here=False, times=5, busy=True)
                self.assertEqual("", account.proven(), "还没回到大世界的不看")
                self.tick(uid, times=account.KNOWN, busy=True)
                self.assertEqual((self.book.tag if good else "", now), (account.proven(), self.book.now))
                if not uid:                         # 看了两分钟都看不清：这一趟不再看
                    self.tick("", times=account.AGAIN_LOOKS, busy=True)
                    self.tick(BIG, times=5, busy=True)
                    self.assertEqual("", account.proven())

    def test_never_known_leaves_the_run_without_a_name(self):
        self.assertEqual("", self.keeper.meet(self.nap))
        self.assertLessEqual(sum(self.naps), account.FIRST_S + 1)        # 每次开跑都白等，等短一点

    def test_will_not_start_when_the_records_cannot_be_separated(self):
        self.fill("大")
        self.tick(BIG, times=account.NEW)
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.uid = SMALL
        with mock.patch.object(account.os, "rename", side_effect=PermissionError(13, "占着")), self.assertRaises(account.Stuck):
            self.keeper.meet(self.nap)
        self.assertEqual(self.book.id_of(BIG), self.book.now)

    def test_stopping_the_task_stops_the_wait(self):
        def stopped(_seconds):
            raise InterruptedError
        with self.assertRaises(InterruptedError):
            self.keeper.meet(stopped)
        self.tick(BIG, times=account.NEW)                    # 锁放开了，盯号照常
        self.assertTrue(self.keeper.sure)

    def test_module_level_call_without_a_keeper(self):
        with mock.patch.object(account, "_keeper", None), mock.patch.object(account, "at", lambda *_: self.book):
            self.assertEqual("", account.meet(self.nap))
        with mock.patch.object(account, "_keeper", self.keeper):
            self.tick(BIG, times=account.NEW)
            self.assertEqual(self.book.tag, account.meet(self.nap))


class MeantTest(KeeperCase):
    """挂机单子是给哪个号定的：开工以前认准了不是它，或者认不出来，都不开始。"""

    def setUp(self):
        super().setUp()
        self.enterContext(mock.patch.object(account, "_keeper", self.keeper))
        self.enterContext(mock.patch.object(account, "at", lambda *_: self.book))
        self.enterContext(mock.patch.object(account, "_meant", lambda: self.meant))
        self.meant, self.naps = "", []
        self.tick(SMALL, times=account.NEW)
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.tick(BIG, times=account.NEW)

    nap = MeetTest.nap

    def away(self, uid):
        """退出去，再用 uid 登进来，还没认。"""
        self.meant = self.book.tag
        self.tick("", here=False, times=account.AWAY_S + 1)
        self.uid = uid

    def test_same_account_goes_on(self):
        self.away(BIG)
        self.assertEqual(self.meant, account.meet(self.nap))
        account.entered(self.nap)

    def test_another_account_is_not_started(self):
        for ask in (account.meet, account.entered):
            self.away(SMALL)
            with self.assertRaisesRegex(account.Stuck, "第 2 个号.*第 1 个号"):
                ask(self.nap)
            self.assertEqual(self.book.id_of(SMALL), self.book.now, "号照样认、照样分开，只是单子不做")
            self.meant = ""
            self.assertEqual(self.book.tag, account.meet(self.nap), "不是单子开始的，照旧")
            self.tick("", here=False, times=account.AWAY_S + 1)
            self.tick(BIG, times=account.NEW)

    def test_cannot_tell_is_not_started(self):
        self.away("")
        with self.assertRaisesRegex(account.Stuck, "认不出"):
            account.meet(self.nap)
        with self.assertRaisesRegex(account.Stuck, "认不出"):
            account.meet(self.nap)                           # 已经当没换放过去的，也要再认一遍
        with mock.patch.object(account, "_waived", lambda: True):
            self.assertEqual(self.meant, account.meet(self.nap), "他看过那句话、说就照这个做的")
            self.uid = SMALL
            self.keeper.let_go()
            with self.assertRaisesRegex(account.Stuck, "第 2 个号.*第 1 个号"):
                account.meet(self.nap)                       # 认出来是别的号，他那句话就不算了
            self.tick("", here=False, times=account.AWAY_S + 1)
        self.uid = BIG
        self.assertEqual(self.meant, account.meet(self.nap))

    def test_looks_again_after_giving_up(self):
        """站在大世界里一分钟认不出来，当没换放过去了：不叫它就再也不看。叫一声，重新认；认准了的不动。"""
        self.assertTrue(account.look_again())
        self.assertTrue(account.proven(), "认准了的不动")
        self.keeper.let_go()
        self.assertEqual((True, ""), (self.keeper.sure, account.proven()))
        self.tick(BIG, times=5)
        self.assertEqual("", account.proven())
        self.keeper._turn.acquire()
        self.assertFalse(account.look_again(), "正忙着认，不在界面线程里等")
        self.keeper._turn.release()
        self.assertTrue(account.look_again())
        self.tick(BIG, times=account.KNOWN)
        self.assertEqual(self.book.tag, account.proven())


class EnteredTest(KeeperCase):
    """游戏刚打开、刚进大世界：可能是用另一个号登进去的。跑图、作业、软件打开都走 camera.enter_world 这一条路。"""

    def enter(self, uid):
        from tests.test_child_prepare import WORLD, Desk
        self.uid = uid
        self.desk = Desk(self, WORLD, opened=True)

        def nap(seconds):
            self.clock += seconds
        with mock.patch.object(account, "_keeper", self.keeper), mock.patch.object(self.desk, "sleep", nap):
            self.desk.enter()

    def test_a_different_account_is_switched_before_going_on(self):
        self.fill("大")
        self.tick(BIG, times=account.NEW)                    # 刚才还认准着，游戏重开了就不能算数
        self.enter(SMALL)
        self.assertEqual(self.book.id_of(SMALL), self.book.now)
        self.assertEqual({}, {name: data for name, data in self.mine().items() if name != "kibo_marks.json"})

    def test_reopening_in_the_middle_of_a_flight_asks_nothing(self):
        from src.kibo import swept
        self.tick(BIG, times=account.NEW)
        with mock.patch.object(swept, "live", lambda: object()):
            self.enter(SMALL)
        self.assertEqual(self.book.id_of(BIG), self.book.now)

    def test_painting_where_you_walk_is_not_a_flight(self):
        """开着「帮我盯着」也有一本看过的地方的账，那不是正在跑图：照样要问是谁。"""
        from src.kibo import swept
        self.fill("大")
        self.tick(BIG, times=account.NEW)
        with mock.patch.object(swept, "live", lambda: swept.Tracker("20261222_103841-hand", hand=True)):
            self.enter(SMALL)
        self.assertEqual(self.book.id_of(SMALL), self.book.now)

    def test_when_it_cannot_be_separated_the_reason_is_shown(self):
        from src.kibo.game_launcher import LaunchPaused
        self.fill("大")
        self.tick(BIG, times=account.NEW)
        with mock.patch.object(account.os, "rename", side_effect=PermissionError(13, "占着")), self.assertRaisesRegex(LaunchPaused, "记录还没分开"), \
                self.assertNoLogs("src.kibo.account", logging.ERROR):
            self.enter(SMALL)

    def test_nobody_watching_nothing_to_ask(self):
        from tests.test_child_prepare import WORLD, Desk
        with mock.patch.object(account, "_keeper", None):
            Desk(self, WORLD, opened=True).enter()


class InUiThreadTest(KeeperCase):
    """挪文件、重新读都在界面线程里做：正收着定位结果的就是它。"""

    def test_the_move_goes_through_run(self):
        ran = []

        def run(act) -> Future:
            ran.append(act)
            done = Future()
            try:
                done.set_result(act())
            except Exception as error:
                done.set_exception(error)
            return done.result()
        self.keeper.run = run
        self.tick(BIG, times=account.NEW)
        self.assertEqual(1, len(ran))


class SweepTest(Case):
    """大地图「扫图」那一份。界面和网页一直拿着 store，只换里面的。"""

    def setUp(self):
        super().setUp()
        from src.kibo.sweep_store import SweepStore
        self.sweep = SweepStore(self.root / "map_sweep.json", legacy=None)
        self.sweep.tracker.set_enabled(True)
        self.sweep.tracker.foot_radius = self.sweep.tracker.mount_radius = 77.
        self.book.join(self.sweep.reload, leave=self.sweep.flush)

    def fly(self, x):
        self.sweep.tracker.record("fls", x, 130, mono=1)
        self.sweep.dirty = True

    def covered(self):
        return int(np.count_nonzero(self.sweep.tracker.grid("fls").cells))

    def test_each_account_has_its_own_and_settings_stay(self):
        self.come(BIG)
        self.fly(120)
        mine, version = self.covered(), self.sweep.tracker.version
        self.assertGreater(mine, 0)
        self.come(SMALL)
        self.assertEqual(0, self.covered())
        self.assertGreater(self.sweep.tracker.version, version)          # 界面靠它知道要重画
        self.assertEqual((True, 77., 77.), (self.sweep.tracker.enabled, self.sweep.tracker.foot_radius, self.sweep.tracker.mount_radius))
        with scan_range.pretend(100):
            self.sweep.tracker.wide = True                               # 半径是照改过的范围换上的，换了号还记得：改回一百米跟着退
            self.come(BIG)
            self.assertTrue(self.sweep.tracker.wide)
            self.come(SMALL)
            self.sweep.tracker.wide = False
        self.sweep.flush()                                               # 没飞过也存一份，开没开扫图记在里面
        self.assertTrue((self.root / "map_sweep.json").exists())
        self.come(BIG)
        self.assertEqual(mine, self.covered())

    def test_nothing_is_recorded_while_unsure(self):
        self.sweep.hold()
        self.fly(120)
        self.assertEqual(0, self.covered())
        self.assertEqual([], self.sweep.release())
        self.fly(120)
        self.assertGreater(self.covered(), 0)

    def test_a_switch_while_unsure_keeps_holding(self):
        self.come(BIG)
        self.sweep.hold()
        self.come(SMALL)
        self.fly(120)
        self.assertEqual(0, self.covered())


class ReadTest(unittest.TestCase):
    """认画面上那一行。"""

    def rows(self, *texts):
        return [[([[i * 10, 0], [i * 10 + 9, 0], [i * 10 + 9, 9], [i * 10, 9]], (text, .99)) for i, text in enumerate(texts)]]

    def ask(self, *texts, size=(1080, 1920)):
        self.part = None

        def ocr(part, cls):
            self.part = part
            return self.rows(*texts)
        return account.read(np.zeros((*size, 3), np.uint8), ocr)

    def test_reads_the_number(self):
        for texts in (("UID:10000000001",), ("UID", ":10000000001"), ("U1D：10000000001",), ("UID: 1000 0000 001",)):
            self.assertEqual(BIG, self.ask(*texts))

    def test_nothing_else_counts(self):
        for texts in ((), ("10000000001",), ("UID:",), ("UID:123",), ("UID:10000O00001x",), ("等级 60",)):
            self.assertEqual("", self.ask(*texts))

    def test_every_size_is_read_at_the_same_scale(self):
        for size in ((720, 1280), (900, 1600), (1080, 1920), (1440, 2560), (2160, 3840), (1080, 2560)):
            self.ask(size=size)
            height, width = self.part.shape[:2]
            self.assertTrue(35 <= height <= 38 and 275 <= width <= 281, (size, height, width))

    def test_no_picture(self):
        self.assertEqual("", account.read(None, self.fail))
        self.assertEqual("", account.read(np.zeros((0, 0, 3), np.uint8), self.fail))

    def test_ocr_says_nothing(self):
        self.assertEqual("", account.read(np.zeros((1080, 1920, 3), np.uint8), lambda part, cls: [None]))


class SharedTest(Case):
    def test_one_folder_one_book(self):
        self.assertIs(account.at(self.root), account.at(str(self.root) + os.sep))

    def test_two_threads_ask_at_once(self):
        """同一个号两边同时要换，只换一次。"""
        from threading import Thread
        self.fill("大")
        self.come(BIG)
        said = []
        threads = [Thread(target=lambda: said.append(self.come(SMALL))) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(["", "", "", "new"], sorted(said))
        self.assertEqual({}, self.mine())


if __name__ == "__main__":
    unittest.main()
